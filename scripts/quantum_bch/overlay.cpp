// Aggregate only. Build with the matching private v3 headers to use the
// producer's exact record codec and transaction packing rules.
#include "incremental.hpp"
#include "behavior.hpp"
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

using Program = array<unsigned char,20>;
struct Seen {
    Program id;
    uint32_t height;
    bool operator<(const Seen& b) const { return id!=b.id ? id<b.id : height<b.height; }
};
struct BtcWindow {
    Program id;
    uint16_t begin, end;
    int64_t sats;
    uint8_t family, inherited, padding[6];
};
static_assert(sizeof(Seen)==24 && sizeof(BtcWindow)==40);

struct Index {
    const Seen *begin, *end;
    size_t bytes;
    explicit Index(const fs::path &path) {
        bytes=fs::file_size(path);
        require(bytes && bytes%sizeof(Seen)==0,"invalid BCH index size");
        int fd=open(path.c_str(),O_RDONLY);
        require(fd>=0,"open BCH index");
        begin=static_cast<const Seen*>(mmap(nullptr,bytes,PROT_READ,MAP_PRIVATE,fd,0));
        close(fd);
        require(begin!=MAP_FAILED,"map BCH index");
        end=begin+bytes/sizeof(Seen);
    }
    ~Index() { munmap((void*)begin,bytes); }
    uint32_t lookup(const string& k) const {
        Program id;
        memcpy(id.data(),k.data()+1,20);
        auto it=lower_bound(begin,end,Seen{id,0});
        return it!=end && it->id==id ? it->height : 0;
    }
};

void make_index(const string& output) {
    vector<Seen> entries;
    string path;
    size_t total=0;
    vector<string> paths;
    while (getline(cin,path)) {
        auto size=fs::file_size(path);
        require(size%sizeof(Seen)==0,"truncated observations");
        paths.push_back(path);
        total+=size/sizeof(Seen);
    }
    require(total>0,"empty BCH input");
    entries.resize(total);
    size_t offset=0;
    for (auto &p:paths) {
        size_t bytes=fs::file_size(p);
        require(offset+bytes/sizeof(Seen)<=total,"changed input");
        ifstream f(p,ios::binary);
        require(bool(f.read(reinterpret_cast<char*>(entries.data()+offset),bytes)),"BCH read");
        offset+=bytes/sizeof(Seen);
    }
    sort(entries.begin(),entries.end());
    auto stop=unique(entries.begin(),entries.end(),[](auto &a,auto &b){return a.id==b.id;});
    ofstream out(output,ios::binary);
    out.write(reinterpret_cast<char*>(entries.data()),(stop-entries.begin())*sizeof(Seen));
    out.close();
    require(out.good(),"BCH index write");
}

struct Cell {
    int64_t sats=0, n=0, groups=0, weight=0;
};
struct Grid {
    // Index masks 1, 2 and 3 are P2PKH, P2WPKH and the deduplicated union.
    map<int, array<Cell,3>> data;
    explicit Grid(bool live=false) {
        data[0];
        for (int t: {1,10,100,1000}) {
            data[t];
            if (live) for(int i=2;i<=10;i++) data[t*i];
        }
    }
    void apply(const Group &g, int sign) {
        if (g.disclosure) return;
        const auto &a=g.rows[1], &b=g.rows[3];
        if (!a.eligible_n && !b.eligible_n) return;
        require(!g.last && !g.rows[0].n && a.n==a.eligible_n && b.n==b.eligible_n,
                "unexpected undisclosed BTC family");
        for (int mask=1;mask<=3;mask++) {
            int64_t n=(mask&1?a.n:0)+(mask&2?b.n:0);
            if (!n) continue;
            auto sats=(mask&1?a.sats:0)+(mask&2?b.sats:0);
            auto wu=migration(g,((mask&1)?2:0)|((mask&2)?8:0));
            for(auto& [threshold,cells]:data) {
                if (a.sats+b.sats<100000000LL*threshold) break;
                auto &c=cells[mask-1];
                c.sats+=sign*sats; c.n+=sign*n; c.groups+=sign; c.weight+=sign*wu;
            }
        }
    }
    void emit() const {
        for (const auto& [level,cells]:data) {
            cout<<" "<<level;
            for (auto &c:cells) {
                require(c.sats>=0 && c.groups>=0 && c.n>=c.groups && c.weight>=0,"negative cell");
                cout<<" "<<c.sats<<" "<<c.n<<" "<<c.groups<<" "<<c.weight;
            }
        }
        cout<<endl;
    }
    void load(istream& input) {
        for(auto& [level,cells]:data) {
            int t;
            require(bool(input>>t) && t==level,"threshold mismatch");
            for (auto &c:cells) require(bool(input>>c.sats>>c.n>>c.groups>>c.weight),"short grid");
        }
    }
};

void history(const Index& idx, const string& path, const string& bounds) {
    ifstream cuts(bounds);
    vector<uint32_t> btc,bch;
    uint32_t h,t;
    while (cuts>>h>>t) {btc.push_back(h);bch.push_back(t);}
    require(!btc.empty() && is_sorted(bch.begin(),bch.end()),"invalid bounds");
    vector<Grid> grids(btc.size());
    vector<Group> balances(btc.size());
    ifstream f(path,ios::binary);
    require(f.good() && fs::file_size(path)%sizeof(BtcWindow)==0,"bad windows");
    auto it=idx.begin;
    BtcWindow w;
    bool more=bool(f.read((char*)&w,sizeof w));
    while (more) {
        Program id=w.id;
        while (it!=idx.end && it->id<id) it++;
        if (it==idx.end) break;
        bool match=it->id==id;
        size_t start=match?lower_bound(bch.begin(),bch.end(),it->height)-bch.begin():0;
        if(match) fill(balances.begin(),balances.end(),Group{});
        do {
            require(w.end<=btc.size() && w.family<=1 && w.begin<w.end,"bad interval");
            if (match) for (size_t i=max(start,size_t(w.begin));i<w.end;i++) {
                auto &a=balances[i].rows[w.family?3:1];
                a.sats+=w.sats; a.eligible_sats+=w.sats; a.n++; a.eligible_n++;
            }
            more=bool(f.read((char*)&w,sizeof w));
        } while(more && w.id==id);
        if (match) for (size_t i=start;i<btc.size();i++) grids[i].apply(balances[i],1);
    }
    require(!f.bad(),"BTC window read failed");
    for (size_t i=0;i<btc.size();i++) {cout<<btc[i];grids[i].emit();}
}

// Use a private secondary. Never open the writer for mutation or change
// its data, lock, flush settings or compaction policy.
struct Secondary {
    db::DB *source=nullptr;
    vector<db::ColumnFamilyHandle*> handles;
    db::ReadOptions ro;
    Secondary(const string& root,const string& scratch) {
        db::Options opt;
        opt.max_open_files=-1;
        opt.paranoid_checks=true;
        ro.fill_cache=false;
        vector<db::ColumnFamilyDescriptor> families{{"default",opt},{"undo",opt}};
        check(db::DB::OpenAsSecondary(opt,root,scratch,families,&handles,&source));
        require(get("config",1)=="v3-step-1 144 980000","unsupported v3 journal");
    }
    ~Secondary() {
        for(auto h:handles) source->DestroyColumnFamilyHandle(h).PermitUncheckedError();
        delete source;
    }
    string get(const string& key,int col=0,bool missing=false) {
        string v;
        auto s=source->Get(ro,handles.at(col),key,&v);
        if (missing && s.IsNotFound()) return {};
        check(s);
        return v;
    }
    // Find each group's oldest before-image since an earlier BTC snapshot.
    Tip before(Tip tip,uint32_t target,map<string,string>& changes) {
        require(target<=tip.block.height && tip.block.height-target<=144,"outside v3 journal");
        while(tip.block.height>target) {
            string raw=get(undo_key(tip.block.height),1);
            db::Slice s(raw);
            require(field(s)==tip.block.hash,"journal fork");
            field(s);
            Tip parent(field(s));
            require(parent.block.height+1==tip.block.height,"journal gap");
            while(!s.empty()) {
                auto key=field(s),v=field(s);
                if(key.size()==21 && key.front()==10) changes[key]=std::move(v);
            }
            tip=parent;
        }
        return tip;
    }
    void compute(const Index& index,const Index& recent,uint32_t height,uint32_t cutoff) {
        auto lookup=[&](const string& key) {
            auto h=index.lookup(key);
            return h?h:recent.lookup(key);
        };
        Tip now(get("!"));
        map<string,string> after,previous;
        auto target=before(now,height,after);
        Grid grid(true);
        uint32_t base,old;
        string hash;
        if (cin>>base>>hash>>old) {
            grid.load(cin);
            auto prior=before(target,base,previous);
            require(prior.block.hash==hash && old<=cutoff,"base mismatch");
            // Newly disclosed BCH keys may not have any BTC activity.
            require(old>=981563,"base predates the fixed BCH index");
            if(old<cutoff) for(auto p=recent.begin;p!=recent.end;++p) {
                if (old<p->height && p->height<=cutoff) {
                    auto key=string(1,char(10)).append((const char*)p->id.data(),20);
                    if (!index.lookup(key)) previous.try_emplace(key,"");
                }
            }
            for (auto& [key,v]:previous) {
                auto first=lookup(key);
                if (!first || first>cutoff) continue;
                if (first<=old && !v.empty()) grid.apply(Group(db::Slice(v)),-1);
                auto current=after.count(key)?after.at(key):get(key,0,true);
                if (!current.empty()) grid.apply(Group(db::Slice(current)),1);
            }
        } else {
            // Seed once, or rebuild after downtime or a reorg.
            auto opts=ro;
            opts.readahead_size=2<<20;
            unique_ptr<db::Iterator> it(source->NewIterator(opts,handles.front()));
            it->Seek(string(1,char(10)));
            auto p=index.begin;
            while(it->Valid() && p!=index.end) {
                auto key=it->key();
                if (key[0]!=10) break;
                require(key.size()==21,"v3 key width");
                int cmp=memcmp(key.data()+1,p->id.data(),20);
                if(cmp<0) it->Next();
                else {
                    if(!cmp && p->height<=cutoff && !after.count(key.ToString()))
                        grid.apply(Group(it->value()),1);
                    ++p;
                }
            }
            check(it->status());
            for(auto p=recent.begin;p!=recent.end;++p) {
                if (p->height>cutoff) continue;
                auto key=string(1,char(10)).append((const char*)p->id.data(),20);
                if(index.lookup(key) || after.count(key)) continue;
                auto value=get(key,0,true);
                if(!value.empty()) grid.apply(Group(db::Slice(value)),1);
            }
            for (auto& [key,v]:after) {
                auto first=lookup(key);
                if (first && first<=cutoff && !v.empty()) grid.apply(Group(db::Slice(v)),1);
            }
        }
        auto &ref=target.totals.cells[0][7];
        cout<<height<<" "<<target.block.hash<<" "<<cutoff<<" "<<ref.sats<<" "<<ref.observed_sats;
        grid.emit();
    }
};

int main(int argc,char** argv) try {
    umask(0077);
    require(argc>=3,"command and paths required");
    string mode=argv[1];
    if (mode=="index" && argc==3) make_index(argv[2]);
    else if (mode=="history" && argc==5) history(Index(argv[2]),argv[3],argv[4]);
    else if (mode=="live" && argc==8)
        Secondary(argv[3],argv[4]).compute(Index(argv[2]),Index(argv[7]),stoul(argv[5]),stoul(argv[6]));
    else throw runtime_error("invalid overlay command");
    return 0;
} catch(const exception& e) {
    cerr<<e.what()<<endl;return 1;
}
