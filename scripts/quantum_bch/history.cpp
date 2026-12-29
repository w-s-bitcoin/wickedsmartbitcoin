// Reconcile a BTC-only historical view with the published v3 grid, then
// difference the two disclosure clocks. No matched destinations are exported.
#include <rocksdb/db.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string_view>
#include <sys/stat.h>
#include <vector>
using namespace std;
namespace fs = std::filesystem;
namespace db = rocksdb;
using Program = array<unsigned char,20>;

void require(bool ok, const char* msg) {
    if (!ok) throw runtime_error(msg);
}
void status(db::Status s) {
    if (!s.ok()) throw runtime_error(s.ToString());
}

struct Count {
    int64_t sats=0, n=0;
    void add(int64_t amount, int sign=1) {
        sats += amount*sign;
        n += sign;
    }
    void merge(Count b) { sats += b.sats; n += b.n; }
    bool operator==(Count b) const { return sats==b.sats && n==b.n; }
};
struct Cell { Count total, exposed; };
struct Milestone {
    uint32_t btc, stamp;
    string hash;
    Cell all, family[2];
};
struct Lifetime {
    int64_t sats;
    Program id;
    uint32_t born, spent;
    uint8_t family;
};
// BTC-only half-open window, before any known Bitcoin disclosure.
struct Window {
    Program id;
    uint16_t begin, end;
    int64_t sats;
    uint8_t family, inherited;
    uint8_t reserved[6]{};
};
static_assert(sizeof(Window)==40);
struct Event {
    Program id;
    uint32_t height;
    bool operator<(const Event& b) const {
        return id!=b.id ? id<b.id : height<b.height;
    }
};
static_assert(sizeof(Event)==24);

int64_t field(string_view& line) {
    int64_t value;
    auto result = from_chars(line.data(),line.data()+line.size(),value);
    require(result.ec==errc() && result.ptr<line.data()+line.size() && *result.ptr=='\t',
            "missing BTC amount or height");
    line.remove_prefix(result.ptr-line.data()+1);
    return value;
}

unsigned nibble(unsigned char x) {
    if (x>='0' && x<='9') return x-'0';
    x |= 32;
    if (x>='a' && x<='f') return x-'a'+10;
    throw runtime_error("invalid hex script");
}

Lifetime parse(string_view line) {
    auto born=field(line), spent=field(line), sats=field(line);
    require(born>0 && born<UINT32_MAX && spent>=0 && spent<UINT32_MAX &&
            (!spent || spent>=born) && sats>=0 && sats<=2100000000000000LL, "bad lifetime");
    Lifetime r{sats,{},uint32_t(born),uint32_t(spent),0};
    if (line.size()==50 && line.substr(0,6)=="76a914" && line.substr(46)=="88ac")
        line.remove_prefix(6);
    else if (line.size()==44 && line.substr(0,4)=="0014") {
        line.remove_prefix(4);
        r.family=1;
    } else throw runtime_error("unexpected BTC script");
    for (int i=0; i<20; ++i) r.id[i]=(nibble(line[2*i])<<4)|nibble(line[2*i+1]);
    return r;
}

uint32_t varint(db::Slice& raw) {
    uint64_t v=0;
    for (int shift=0; shift<=28 && raw.size(); shift+=7) {
        auto b=uint8_t(raw[0]);
        raw.remove_prefix(1);
        v|=uint64_t(b&127)<<shift;
        if (b<128 && v<=UINT32_MAX) return uint32_t(v);
    }
    throw runtime_error("bad v3 history");
}

struct Frozen {
    unique_ptr<db::DB> store;
    unique_ptr<db::Iterator> it;
    Frozen(const string& path, uint32_t height, const string& hash) {
        db::Options opt;
        opt.max_open_files=192;
        opt.paranoid_checks=true;
        db::DB* ptr=nullptr;
        status(db::DB::OpenForReadOnly(opt,path,&ptr));
        store.reset(ptr);
        db::ReadOptions ro;
        ro.fill_cache=false;
        ro.readahead_size=2<<20;
        string raw;
        status(store->Get(ro,"!",&raw));
        istringstream in(raw);
        uint32_t h;
        string b;
        require(bool(in>>h>>b) && h==height && b==hash,"frozen v3 anchor mismatch");
        it.reset(store->NewIterator(ro));
        it->Seek(string(1,char(10)));
    }
    uint32_t first_disclosure(const Program& id) {
        // The standard v3 key family has namespace byte 10. Each packed
        // group begins with family mask, first receipt and first disclosure.
        while (it->Valid()) {
            auto k=it->key();
            require(k.size()==21 && k[0]==10, "missing v3 program");
            int cmp=memcmp(k.data()+1,id.data(),20);
            if (cmp<0) {it->Next(); continue;}
            require(cmp==0,"BTC lifetime absent from v3 store");
            auto v=it->value();
            require(v.size()>=4, "short v3 group");
            v.remove_prefix(1);
            require(varint(v)>0,"invalid first receipt");
            return varint(v);
        }
        status(it->status());
        throw runtime_error("exhausted v3 groups");
    }
};

vector<Milestone> load(const fs::path& root) {
    ifstream f(root/"milestones.tsv");
    vector<Milestone> points;
    string line;
    while (getline(f,line)) {
        Milestone p{};
        istringstream in(line);
        require(bool(in>>p.btc>>p.hash>>p.stamp) && p.btc>=480000 && p.btc%10000==0 &&
                (points.empty() || (p.btc==points.back().btc+10000 && p.stamp>points.back().stamp)),
                "invalid milestone");
        for (auto c : {&p.all,&p.family[0],&p.family[1]})
            require(bool(in>>c->total.sats>>c->total.n>>c->exposed.sats>>c->exposed.n), "bad v3 cell");
        points.push_back(p);
    }
    require(!points.empty() && points.size()<65535,"bad grid size");
    return points;
}

size_t index_at(const vector<Milestone>& points, uint32_t height) {
    if (height<=points.front().btc) return 0;
    return min(points.size(),size_t((height-points.front().btc+9999)/10000));
}

template<class T> void change(vector<T>& series, size_t first, size_t last, int64_t amount) {
    if (first>=last) return;
    series[first].add(amount);
    series[last].add(amount,-1);
}

void prepare(const fs::path& root, const vector<Milestone>& points, const string& store,
             uint32_t height, const string& hash) {
    require(height>=points.back().btc, "stale v3 store");
    Frozen source(store,height,hash);
    vector<Lifetime> rows;
    uint64_t bytes=fs::file_size(root/"btc.tsv");
    require(bytes<=size_t(60)<<30, "check available memory for BTC sort");
    rows.reserve(bytes/55+1);
    ifstream f(root/"btc.tsv");
    string line;
    while (getline(f,line)) {
        rows.push_back(parse(line));
        if (rows.size()%50000000==0) cout<<"Read "<<rows.size()<<" BTC outputs"<<endl;
    }
    require(f.eof() && !rows.empty(), "BTC source read failed");
    cout<<"Sorting "<<rows.size()<<" lifetimes"<<endl;
    sort(rows.begin(),rows.end(),[](const Lifetime& a,const Lifetime& b){return a.id<b.id;});
    vector<Count> total[2], exposed[2];
    for (int i=0; i<2; ++i) {
        total[i].resize(points.size()+1);
        exposed[i].resize(points.size()+1);
    }
    ofstream out(root/"windows.part",ios::binary);
    size_t groups=0;
    for (size_t i=0; i<rows.size();) {
        auto id=rows[i].id;
        uint32_t disclosure=source.first_disclosure(id);
        require(disclosure<=height, "disclosure after BTC reference");
        const size_t known=disclosure ? index_at(points,disclosure) : points.size();
        do {
            auto& row=rows[i++];
            auto from=index_at(points,row.born);
            auto until=row.spent ? index_at(points,row.spent) : points.size();
            require(from<until, "no milestone within BTC lifetime");
            change(total[row.family],from,until,row.sats);
            change(exposed[row.family],max(from,known),until,row.sats);
            // Only the time span prior to BTC disclosure can contribute.
            if (from<known) {
                Window w{};
                w.id=id;
                w.begin=from;
                w.end=min(until,known);
                w.sats=row.sats;
                w.family=row.family;
                w.inherited=row.born<478559;
                out.write(reinterpret_cast<const char*>(&w),sizeof w);
            }
        } while (i<rows.size() && rows[i].id==id);
        if (++groups%50000000==0) cout<<"Checked "<<groups<<" BTC groups"<<endl;
    }
    out.close();
    require(out.good(),"BTC window write failed");
    ofstream audit(root/"reconciliation.csv");
    audit<<"btc_height,family,sats,outputs,exposed_sats,exposed_outputs\n";
    for (int k=0;k<2;++k) {
        Count t{},e{};
        for (size_t i=0;i<points.size();++i) {
            auto& p=points[i];
            auto& c=p.family[k];
            t.merge(total[k][i]);
            e.merge(exposed[k][i]);
            audit<<p.btc<<","<<(k?"P2WPKH":"P2PKH")<<","<<t.sats<<","<<t.n<<","<<e.sats<<","<<e.n<<'\n';
            if (!(t==c.total && e==c.exposed)) {
                cerr<<p.btc<<" family "<<k<<" total "<<t.sats<<" vs "<<c.total.sats
                    <<" n "<<t.n<<" vs "<<c.total.n<<" exposed "<<e.sats<<" vs "<<c.exposed.sats
                    <<" n "<<e.n<<" vs "<<c.exposed.n<<endl;
                throw runtime_error("v3 reconciliation failed");
            }
        }
    }
    audit.close();
    require(audit.good(),"reconciliation write failed");
    fs::rename(root/"windows.part",root/"windows.bin");
    cout<<"Reconciled "<<points.size()<<" heights and "<<groups<<" groups"<<endl;
}

void tally(const fs::path& root, const vector<Milestone>& points, const fs::path& eventdir) {
    vector<uint32_t> bch;
    ifstream bounds(root/"bounds.tsv");
    for (const auto& p : points) {
        uint32_t btc,h;
        require(bool(bounds>>btc>>h) && btc==p.btc && (bch.empty() || bch.back()<=h), "bad BCH cutoff");
        bch.push_back(h);
    }
    vector<Event> events;
    vector<fs::path> paths;
    size_t n=0;
    for (uint32_t lo=478559;lo<=bch.back();lo+=500) {
        auto path=eventdir/(to_string(lo)+"-"+to_string(min(lo+499,bch.back()))+".events");
        paths.push_back(path);
        auto size=fs::file_size(path);
        require(size%sizeof(Event)==0, "invalid event file");
        n+=size/sizeof(Event);
    }
    events.resize(n);
    size_t pos=0;
    for (const auto& path:paths) {
        ifstream f(path,ios::binary);
        size_t size=fs::file_size(path);
        if (size) require(bool(f.read(reinterpret_cast<char*>(events.data()+pos),size)), "event read failed");
        pos+=size/sizeof(Event);
    }
    require(pos && pos==n, "event count mismatch");
    sort(events.begin(),events.end());
    events.erase(unique(events.begin(),events.end(),[](auto& a,auto& b){return a.id==b.id;}),events.end());
    cout<<"BCH distinct programs "<<events.size()<<endl;
    vector<Count> extra[2], inherited(points.size()+1);
    for (auto& v:extra) v.resize(points.size()+1);
    auto file=root/"windows.bin";
    require(fs::file_size(file)%sizeof(Window)==0, "partial BTC data");
    ifstream in(file,ios::binary);
    Window w;
    size_t j=0;
    while (in.read(reinterpret_cast<char*>(&w),sizeof w)) {
        require(w.family<2 && w.begin<w.end && w.end<=points.size(), "bad BTC interval");
        while (j<events.size() && events[j].id<w.id) ++j;
        if (j==events.size() || events[j].id!=w.id) continue;
        size_t known=lower_bound(bch.begin(),bch.end(),events[j].height)-bch.begin();
        size_t from=max(known,size_t(w.begin));
        change(extra[w.family],from,w.end,w.sats);
        if (w.inherited) change(inherited,from,w.end,w.sats);
    }
    require(in.eof() && !in.bad(), "BTC window read error");
    ofstream result(root/"delta.part");
    Count sums[2]{}, pre{};
    for (size_t i=0;i<points.size();++i) {
        result<<points[i].btc;
        int64_t sats=0;
        for (int k=0;k<2;++k) {
            sums[k].merge(extra[k][i]);
            auto& c=points[i].family[k];
            require(sums[k].sats>=0 && sums[k].sats<=c.total.sats-c.exposed.sats &&
                    sums[k].n>=0 && sums[k].n<=c.total.n-c.exposed.n, "invalid increment");
            sats+=sums[k].sats;
            result<<"\t"<<sums[k].sats<<"\t"<<sums[k].n;
        }
        pre.merge(inherited[i]);
        require(pre.sats>=0 && pre.sats<=sats,"invalid pre-fork amount");
        result<<"\t"<<pre.sats<<"\t"<<pre.n<<'\n';
    }
    result.close();
    require(result.good(),"result write failed");
    fs::rename(root/"delta.part",root/"delta.tsv");
}

int main(int argc,char** argv) try {
    umask(0077);
    require(argc>=4,"usage: history prepare DIR STORE HEIGHT HASH | history tally DIR EVENTS");
    fs::path root(argv[2]);
    auto points=load(root);
    if (string(argv[1])=="prepare" && argc==6)
        prepare(root,points,argv[3],stoul(argv[4]),argv[5]);
    else if (string(argv[1])=="tally" && argc==4)
        tally(root,points,argv[3]);
    else throw runtime_error("bad arguments");
} catch (const exception& e) {
    cerr<<e.what()<<endl;
    return 1;
}
