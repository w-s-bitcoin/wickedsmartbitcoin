// Read-only projection of the private, deduplicated disclosure set.
// No addresses, proofs, or individual balances leave the worker.
#include "incremental.hpp"
#include "behavior.hpp"
#include <sys/stat.h>

struct Secondary {
    db::DB *source=nullptr;
    vector<db::ColumnFamilyHandle*> handles;
    db::ReadOptions ro;
    Secondary(const string &root,const string &scratch) {
        db::Options opts;
        opts.max_open_files=-1;
        opts.paranoid_checks=true;
        ro.fill_cache=false;
        vector<db::ColumnFamilyDescriptor> families{{"default",opts},{"undo",opts}};
        check(db::DB::OpenAsSecondary(opts,root,scratch,families,&handles,&source));
    }
    ~Secondary() {
        for (auto handle:handles) source->DestroyColumnFamilyHandle(handle).PermitUncheckedError();
        delete source;
    }
    string get(const string &key,int col=0) {
        string value;
        auto result=source->Get(ro,handles.at(col),key,&value);
        if (!col && result.IsNotFound()) return {};
        check(result);
        return value;
    }
};

using Cell=array<int64_t,4>;
struct Grid {
    map<int,array<Cell,3>> levels;
    Grid() {
        levels[0];
        for (int unit:{1,10,100,1000})
            for(int i=1;i<=10;i++) levels[unit*i];
    }
    void add(const Group &group,int family) {
        const auto &r=group.rows.at(family);
        if (group.disclosure || !r.n) return;
        require(!group.last && r.eligible_n==r.n && r.eligible_sats==r.sats,
                "unexpected undisclosed family");
        auto wu=migration(group,1U<<family);
        for (auto &[t,cells]:levels) {
            if (r.sats<t*100000000LL) break;
            for(int i:{family==2?0:1,2}) {
                auto &c=cells[i];
                c[0]+=r.sats; c[1]+=r.n; c[2]++; c[3]+=wu;
            }
        }
    }
    void emit() const {
        for (const auto &[t,cells]:levels) {
            cout<<" "<<t;
            for(const auto &cell:cells) for(auto value:cell) cout<<" "<<value;
        }
        cout<<endl;
    }
};

int main(int argc,char** argv) try {
    umask(0077);
    require(argc==4,"expected private v3 store, scratch and target");
    uint32_t target=stoul(argv[3]);
    map<string,string> policies;
    char tag;
    while(cin.get(tag)) {
        require(tag==12 || tag==14,"unsupported family");
        string key(1,tag);
        key.resize(tag==12?21:33);
        require(bool(cin.read(&key[1],key.size()-1)),"short private record");
        require(policies.emplace(key,"").second,"duplicate private record");
    }
    require(cin.eof() && !policies.empty(),"missing records");
    Secondary dbs(argv[1],argv[2]);
    require(dbs.get("config",1)=="v3-step-1 144 980000","unknown journal");
    Tip tip(dbs.get("!"));
    require(target>=981359 && target<=tip.block.height && tip.block.height-target<=144,"outside journal");
    for(auto &[key,value]:policies) value=dbs.get(key);
    // Restore the selected block when the producer has already advanced.
    while(tip.block.height>target) {
        string raw=dbs.get(undo_key(tip.block.height),1);
        db::Slice s(raw);
        require(field(s)==tip.block.hash,"journal fork");
        field(s);
        Tip parent(field(s));
        require(parent.block.height+1==tip.block.height,"journal gap");
        while(!s.empty()) {
            auto key=field(s), before=field(s);
            if(auto p=policies.find(key);p!=policies.end()) p->second=std::move(before);
        }
        tip=parent;
    }
    Grid grid;
    for(const auto &[key,value]:policies) {
        if(!value.empty()) grid.add(Group(db::Slice(value)),key[0]-10);
    }
    const auto &total=tip.totals.cells[0][7];
    cout<<target<<" "<<tip.block.hash<<" "<<total.sats<<" "<<total.observed_sats;
    grid.emit();
    return 0;
} catch(const exception& e) {
    cerr<<e.what()<<endl;
    return 1;
}
