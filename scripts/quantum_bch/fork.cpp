// Verify raw BCH block commitments and compact recognized public disclosures.
// No BTC data or balances here. All scratch data stays local.
#define OPENSSL_SUPPRESS_DEPRECATED
#include <openssl/ripemd.h>
#include <openssl/sha.h>
#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string_view>
#include <sys/stat.h>
#include <vector>

using namespace std;
namespace fs = std::filesystem;
using Digest = array<unsigned char, 32>;
using Program = array<unsigned char, 20>;
constexpr unsigned first = 478559;

void check(bool ok, const char* msg) {
    if (!ok) throw runtime_error(msg);
}

Digest sha(const void* data, size_t size) {
    Digest d;
    SHA256_CTX c;
    SHA256_Init(&c);
    SHA256_Update(&c, data, size);
    SHA256_Final(d.data(), &c);
    return d;
}
Digest double_sha(string_view input) {
    auto d = sha(input.data(), input.size());
    return sha(d.data(), d.size());
}

struct Cursor {
    string_view rest;
    string_view take(size_t n) {
        check(n <= rest.size(), "truncated BCH record");
        auto result = rest.substr(0, n);
        rest.remove_prefix(n);
        return result;
    }
    uint64_t number(size_t size) {
        uint64_t value = 0;
        auto bytes = take(size);
        for (size_t i=0; i<size; ++i)
            value |= uint64_t(uint8_t(bytes[i])) << (i*8);
        return value;
    }
    size_t compact() {
        auto tag = number(1);
        if (tag < 253) return tag;
        auto n = number(1u << (tag-252));
        check(n >= (tag==253 ? 253 : tag==254 ? 65536 : 4294967296ULL) && n <= rest.size(),
              "bad compact length");
        return n;
    }
    bool push(string_view& data) {
        if (rest.empty()) return false;
        auto op = number(1);
        if (op > 78) return false;
        if (op >= 76) {
            size_t bytes = 1u << (op-76);
            if (rest.size() < bytes) return false;
            op = number(bytes);
        }
        if (op > rest.size()) return false;
        data = take(op);
        return true;
    }
};

bool is_key(string_view key) {
    return (key.size()==33 && (key[0]==2 || key[0]==3)) || (key.size()==65 && key[0]==4);
}

struct Event {
    Program program;
    uint32_t height;
    bool operator<(const Event& other) const {
        return program != other.program ? program < other.program : height < other.height;
    }
};
static_assert(sizeof(Event)==24, "unexpected layout");

struct Scan {
    uint32_t height = 0;
    uint64_t transactions = 0, inputs = 0, regular = 0, scripts = 0;
    vector<Event> events;
    void record(string_view key) {
        auto d = sha(key.data(), key.size());
        Program id;
        RIPEMD160(d.data(), d.size(), id.data());
        events.push_back({id, height});
    }
    void standard_script(string_view script) {
        // P2PK or canonical bare m-of-n, also when revealed as a redeem script.
        if (script.size() < 35) return;
        Cursor c{script};
        string_view k;
        if (uint8_t(script.back())==0xac) {
            if (c.push(k) && c.rest.size()==1 && is_key(k)) {
                record(k);
                ++scripts;
            }
        } else if (uint8_t(script.back())==0xae) {
            const auto required = int(c.number(1)) - 80;
            int count = 0;
            array<string_view,16> keys;
            while (c.rest.size()>2) {
                if (!c.push(k) || !is_key(k) || count==16) return;
                keys[count++] = k;
            }
            if (c.rest.size()!=2 || required<1 || count<required || c.rest[0]!=80+count) return;
            for (int i=0; i<count; ++i) record(keys[i]);
            scripts += count;
        }
    }
    void unlock(string_view script) {
        Cursor c{script};
        string_view data, previous;
        unsigned n = 0;
        while (!c.rest.empty()) {
            previous = data;
            if (!c.push(data)) return;
            ++n;
        }
        // A standard legacy signature or BCH Schnorr signature followed by
        // the exact serialized key. Skip arbitrary pushes, including OP_RETURNs.
        if (n==2 && is_key(data) && (previous.size()==65 ||
              (previous.size()>=9 && previous.size()<=73 && previous.front()==0x30))) {
            record(data);
            ++regular;
        } else if (n) {
            standard_script(data);
        }
    }
    void parse(string_view raw, string_view expected) {
        Cursor c{raw};
        check(c.take(80) == expected, "BCH header mismatch");
        size_t count = c.compact();
        check(count && count <= raw.size()/10, "bad transaction count");
        transactions += count;
        vector<Digest> layer;
        layer.reserve(count);
        for (size_t tx=0; tx<count; ++tx) {
            const auto start = c.rest;
            c.take(4);
            auto nin = c.compact();
            check(nin && (tx || nin==1), "invalid input count");
            for (size_t i=0; i<nin; ++i) {
                c.take(36);
                auto script = c.take(c.compact());
                if (tx) {
                    ++inputs;
                    unlock(script);
                }
                c.take(4);
            }
            auto nout = c.compact();
            check(nout, "missing outputs");
            for (size_t i=0; i<nout; ++i) {
                c.take(8);
                standard_script(c.take(c.compact()));
            }
            c.take(4);
            layer.push_back(double_sha(start.substr(0, start.size()-c.rest.size())));
        }
        check(c.rest.empty(), "trailing bytes in BCH block");
        while (layer.size()>1) {
            size_t n = layer.size();
            if (n%2) layer.push_back(layer.back());
            for (size_t i=0; i<n; i+=2) {
                check(i+1==n || layer[i]!=layer[i+1], "duplicate merkle pair");
                layer[i/2] = double_sha({reinterpret_cast<const char*>(&layer[i]),64});
            }
            layer.resize((n+1)/2);
        }
        check(!memcmp(layer[0].data(),expected.data()+36,32), "transaction commitment mismatch");
    }
};

string read_bytes(ifstream& in, size_t n) {
    string data(n,0);
    check(bool(in.read(data.data(), n)), "incomplete block file");
    return data;
}

int main(int argc, char** argv) try {
    umask(0077);
    check(argc==6,"usage: fork HEADERS BLOCKS_DIR OUT_DIR START STOP");
    auto headers = ifstream(argv[1], ios::binary);
    fs::path src(argv[2]), out(argv[3]);
    fs::create_directories(out);
    uint32_t begin = stoul(argv[4]), end = stoul(argv[5]);
    check(begin>=first && end>=begin, "invalid BCH bounds");
    headers.seekg(uint64_t(begin-first)*80);
    for (auto lo=begin; lo<=end; lo+=500) {
        auto hi = min(end,lo+499);
        auto stem = to_string(lo)+"-"+to_string(hi);
        auto file = out/(stem+".events");
        if (fs::exists(file)) {
            headers.seekg((hi-lo+1)*80, ios::cur);
            continue;
        }
        auto path = src/(stem+".bin");
        if (!fs::exists(path)) return 2;  // download still in progress
        ifstream input(path, ios::binary);
        Scan scan;
        for (scan.height=lo; scan.height<=hi; ++scan.height) {
            uint32_t size;
            check(bool(input.read(reinterpret_cast<char*>(&size),4)) && size<=128*1024*1024,
                  "bad frame size");
            auto header = read_bytes(headers,80);
            scan.parse(read_bytes(input,size), header);
        }
        check(input.peek()==EOF, "unexpected block");
        auto& v = scan.events;
        sort(v.begin(),v.end());
        v.erase(unique(v.begin(),v.end(),[](auto& a,auto& b){return a.program==b.program;}),v.end());
        auto tmp = file.string()+".part";
        ofstream f(tmp,ios::binary);
        f.write(reinterpret_cast<const char*>(v.data()),v.size()*sizeof(Event));
        f.close();
        check(f.good(),"writing compact BCH data failed");
        auto digest = sha(v.data(),v.size()*sizeof(Event));
        ofstream summary(file.string()+".txt");
        summary<<lo<<" "<<hi<<" "<<scan.transactions<<" "<<scan.inputs<<" "<<scan.regular
               <<" "<<scan.scripts<<" "<<v.size()<<" ";
        for (auto byte:digest) summary<<"0123456789abcdef"[byte>>4]<<"0123456789abcdef"[byte&15];
        summary<<'\n';
        summary.close();
        check(summary.good(),"writing source counts failed");
        fs::rename(tmp,file);
        if ((lo-begin)%10000==0 || hi==end)
            cout<<lo<<"-"<<hi<<" verified, "<<scan.transactions<<" tx, "<<v.size()<<" distinct programs"<<endl;
    }
    return 0;
} catch (const exception& e) {
    cerr<<e.what()<<endl;
    return 1;
}
