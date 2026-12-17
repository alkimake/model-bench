"""Eight small self-contained maintenance tasks. Only files + prompt enter Pi's namespace."""

TASKS = {}


def task(key, title, language, problem, source, public, hidden, reference, cmd, grade, extra=None):
    files = {**source, **public, **(extra or {})}
    prompt = (
        problem
        + "\nInspect the repository and implement the change. You may modify only "
        + ", ".join(source)
        + ". Use the installed tools and no network. Run the public check: "
        + cmd
        + ". Briefly report the change and test result. You have up to 16 model turns."
    )
    TASKS[key] = {
        "title": title,
        "language": language,
        "prompt": prompt,
        "files": files,
        "allowed": list(source),
        "hidden": hidden,
        "reference": reference,
        "check": cmd,
        "grade": grade,
    }


task(
    "cache",
    "Coalesce cache misses",
    "TypeScript",
    "Fix the asynchronous cache. Concurrent reads of one uncached key must share a load. Cache even falsy values for ttl milliseconds from successful resolution, expiring exactly at the deadline. Retry on rejection. clear(k) must detach any pending load immediately. Old callers still get their result, but stale work must never replace or remove newer entries.",
    {
        "cache.ts": """export class Cache<T> {
  entries = new Map<string, {value:T, end:number}>();
  ttl:number; now:()=>number;
  constructor(ttl:number, now:()=>number) {this.ttl=ttl;this.now=now;}
  async get(k:string, load:()=>Promise<T>):Promise<T> {
    const hit=this.entries.get(k);
    if (hit?.value && hit.end >= this.now()) return hit.value;
    const end=this.now()+this.ttl;
    const value=await load();
    this.entries.set(k,{value,end});
    return value;
  }
  clear(k:string) { this.entries.delete(k); }
}
"""
    },
    {
        "test.ts": """import {Cache} from './cache.ts';
import assert from 'node:assert/strict';
const c=new Cache<number>(10,()=>0);
let n=0; const get=async()=>++n;
assert.deepEqual(await Promise.all([c.get('a',get),c.get('a',get)]),[1,1]);
assert.equal(n,1);
"""
    },
    {
        "accept.ts": """import {Cache} from './cache.ts';
import assert from 'node:assert/strict';
let now=0, n=0;
const c=new Cache<number>(10,()=>now);
const slow=Promise.withResolvers<number>();
const f=c.get('x',()=>slow.promise);
await Promise.resolve(); now=17; slow.resolve(0); assert.equal(await f,0);
now=26; assert.equal(await c.get('x',async()=>++n),0);
now=27; assert.equal(await c.get('x',async()=>++n),1);
await assert.rejects(c.get('r',async()=>{throw Error('test')}));
assert.equal(await c.get('r',async()=>9),9);
for (const reject of [false,true]) {
 const k='pending'+reject, old=Promise.withResolvers<number>();
 const p=c.get(k,()=>old.promise); await Promise.resolve(); c.clear(k);
 assert.equal(await c.get(k,async()=>42),42);
 if(reject){old.reject(Error('x')); await assert.rejects(p)}
 else {old.resolve(3);assert.equal(await p,3)}
 assert.equal(await c.get(k,async()=>0),42);
}
"""
    },
    {
        "cache.ts": """export class Cache<T> {
  entries=new Map(); ttl:number; now:()=>number;
  constructor(t:number,n:()=>number){this.ttl=t;this.now=n}
  async get(k:string, load:()=>Promise<T>){
    const hit=this.entries.get(k);
    if(hit && hit.end>this.now())return hit.p;
    const entry={p:Promise.resolve().then(load),end:Infinity};
    this.entries.set(k,entry);
    try { const v=await entry.p; entry.end=this.now()+this.ttl; return v }
    catch(e){if(this.entries.get(k)===entry)this.clear(k);throw e}
  }
  clear(k:string){this.entries.delete(k)}
}
"""
    },
    "node test.ts",
    "node accept.ts",
)

task(
    "paging",
    "Stable tenant pagination",
    "Python / SQL",
    "Complete list_page(db, tenant, limit, cursor=None). Return (list_of_ids, next_cursor) for visible rows in this tenant only. Order by created DESC then id ASC. Cursor is (created,id) for the last returned row only when more exist. Exclude the boundary even when that row is removed. Reject limits outside 1..50 with ValueError. Use a parameterized query bounded by limit+1, no OFFSET.",
    {
        "feed.py": """def list_page(db, tenant, limit, cursor=None):
    rows=db.execute('SELECT id, created FROM events WHERE tenant=? ORDER BY created DESC LIMIT ?', (tenant,limit))
    return [r[0] for r in rows], None
"""
    },
    {
        "test.py": """import sqlite3
from feed import list_page
db=sqlite3.connect(':memory:')
db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, created INTEGER, tenant TEXT, visible INTEGER)')
db.executemany('INSERT INTO events VALUES (?,?,?,?)',[(3,10,'a',1),(1,10,'a',1),(2,11,'a',0)])
assert list_page(db,'a',1)==([1],(10,1))
assert list_page(db,'a',1,(10,1))==([3],None)
"""
    },
    {
        "accept.py": r"""import sqlite3
from feed import list_page
db=sqlite3.connect(':memory:')
db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, created INTEGER, tenant TEXT, visible INTEGER)')
db.executemany('INSERT INTO events VALUES (?,?,?,?)',[(2,8,'a',1),(5,8,'a',1),(1,7,'a',1),(6,7,'a',1),(7,7,'b',1),(9,6,'a',0),(10,8,"O'Neil",1)])
assert list_page(db,"O'Neil",2)==([10],None)
assert list_page(db,'a',2)==([2,5],(8,5))
db.execute('DELETE FROM events WHERE id=5')
db.execute("INSERT INTO events VALUES(11,9,'a',1)")
assert list_page(db,'a',2,(8,5))==([1,6],None)
assert list_page(db,'a',2,(7,6))==([],None)
for n in (0,-1,51):
    try: list_page(db,'a',n)
    except ValueError: pass
    else: raise AssertionError('limit')
import re
queries=[]
db.set_trace_callback(queries.append)
assert list_page(db,'a',1,(8,2))==([1],(7,1))
assert any(re.search(r'limit\s+2\b',sql,re.I) and 'offset' not in sql.lower() for sql in queries)
"""
    },
    {
        "feed.py": """def list_page(db, tenant, limit, cursor=None):
    if not 1<=limit<=50: raise ValueError
    sql='SELECT id, created FROM events WHERE visible=1 AND tenant=?'
    params=[tenant]
    if cursor is not None:
        sql+=' AND (created<? OR (created=? AND id>?))'
        params.extend([cursor[0],*cursor])
    rows=db.execute(sql+' ORDER BY created DESC,id ASC LIMIT ?',params+[limit+1]).fetchall()
    return [r[0] for r in rows[:limit]], rows[limit-1][::-1] if len(rows)>limit else None
"""
    },
    "python3 test.py",
    "python3 accept.py",
)

task(
    "registry",
    "Concurrent label registry",
    "Go",
    "Make a zero-value Registry safe for concurrent use. Set must take a snapshot of the supplied slice. Get must return an independent copy. Get of a missing key returns nil. Callers can change their slices after Set returns. Preserve the public API.",
    {
        "registry.go": """package registry
type Registry struct { values map[string][]string }
func (r *Registry) Set(k string, v []string) { r.values[k]=v }
func (r *Registry) Get(k string) []string { return r.values[k] }
"""
    },
    {
        "registry_test.go": """package registry
import "testing"
func TestRoundTrip(t *testing.T){
 var r Registry
 r.Set("x",[]string{"a"})
 if r.Get("x")[0]!="a"{ t.Fatal("wrong label") }
}
"""
    },
    {
        "accept_test.go": """package registry
import ("testing";"sync")
func TestIsolation(t *testing.T){
 var r Registry
 if r.Get("missing")!=nil { t.Fatal("missing") }
 a:=[]string{"one"}; r.Set("x",a); a[0]="two"
 b:=r.Get("x"); if b[0]!="one"{t.Fatal("write alias")}; b[0]="three"
 if r.Get("x")[0]!="one"{t.Fatal("read alias")}
}
func TestParallel(t *testing.T){
 var r Registry; var wg sync.WaitGroup
 for i:=0;i<8;i++ {wg.Add(1); go func(){defer wg.Done()
 for j:=0;j<500;j++ {r.Set("x",[]string{"a"}); v:=r.Get("x");v[0]="b"} }()}
 wg.Wait()
}
"""
    },
    {
        "registry.go": """package registry
import "sync"
type Registry struct { mu sync.Mutex; values map[string][]string }
func (r *Registry) Set(k string,v []string){
 r.mu.Lock(); defer r.mu.Unlock()
 if r.values==nil { r.values=make(map[string][]string) }; r.values[k]=append([]string(nil),v...)
}
func (r *Registry) Get(k string) []string {
 r.mu.Lock(); defer r.mu.Unlock(); return append([]string(nil),r.values[k]...)
}
"""
    },
    "go test ./...",
    "go test -race ./...",
    {"go.mod": "module registry\n\ngo 1.24\n"},
)

task(
    "billing",
    "Idempotent balance updates",
    "Python / SQL",
    "Fix credit so retries survive reconnects. A new positive integer amount adds to an existing balance and returns True. Reusing an operation ID for identical user and amount returns False. Conflicting reuse or invalid amount raises ValueError, missing account raises KeyError. Rejected attempts must leave all data unchanged and allow retry. Commit each call on success. The supplied schema already exists.",
    {
        "ledger.py": """def credit(db, op, user, amount):
    with db:
        db.execute('UPDATE wallets SET balance=balance+? WHERE user=?',(amount,user))
    return True
"""
    },
    {
        "test.py": """import sqlite3
from ledger import credit
def create(db):
    db.executescript('''CREATE TABLE wallets(user TEXT PRIMARY KEY, balance INTEGER);
    CREATE TABLE receipts(op TEXT PRIMARY KEY, user TEXT, amount INTEGER);
    INSERT INTO wallets VALUES ('a',0),('b',20);''')
if __name__=='__main__':
    db=sqlite3.connect(':memory:')
    create(db)
    assert credit(db,'one','a',2) is True
    assert credit(db,'one','a',2) is False
"""
    },
    {
        "accept.py": """from test import create,credit,sqlite3
db=sqlite3.connect('/tmp/ledger')
create(db)
assert credit(db,'a','b',5) is True
db.close()
db=sqlite3.connect('/tmp/ledger')
assert credit(db,'a','b',5) is False
for op,user,n,kind in [('a','a',5,ValueError),('a','b',8,ValueError),('f','z',2,KeyError),
                       ('g','b',0,ValueError),('h','b',-1,ValueError),('i','b',1.5,ValueError),('j','b',True,ValueError)]:
    try: credit(db,op,user,n)
    except kind: pass
    else: raise AssertionError((op,user,n))
assert db.execute('SELECT count(*) FROM receipts').fetchone()==(1,)
assert credit(db,'f','a',2) is True
assert db.execute('SELECT * FROM wallets ORDER BY user').fetchall()==[('a',2),('b',25)]
"""
    },
    {
        "ledger.py": """def credit(db,op,user,amount):
    if type(amount) is not int or amount<=0: raise ValueError
    with db:
        if db.execute('INSERT OR IGNORE INTO receipts VALUES(?,?,?)',(op,user,amount)).rowcount==0:
            if db.execute('SELECT user,amount FROM receipts WHERE op=?',(op,)).fetchone()!=(user,amount): raise ValueError
            return False
        if not db.execute('UPDATE wallets SET balance=balance+? WHERE user=?',(amount,user)).rowcount: raise KeyError(user)
        return True
"""
    },
    "python3 test.py",
    "python3 accept.py",
)

task(
    "cli",
    "Layered CLI settings",
    "Python",
    "Implement the configuration contract in SPEC.md in both the parser and the resolver. Keep the resolve(argv, env, cfg) interface, returning exactly the documented dict.",
    {
        "cli.py": """import argparse
def parse(argv):
    p=argparse.ArgumentParser()
    p.add_argument('--jobs',type=int,default=4)
    p.add_argument('--color',action='store_true')
    return p.parse_args(argv)
""",
        "settings.py": """from cli import parse
def resolve(argv,env,cfg):
    a=parse(argv)
    return dict(jobs=a.jobs or cfg.get('jobs'),color=a.color or bool(env.get('APP_COLOR')))
""",
    },
    {
        "test.py": """from settings import resolve
assert resolve([],{'APP_JOBS':'0'},{'color':True})=={'jobs':0,'color':True}
assert resolve(['--no-color'],{}, {'color':True})['color'] is False
"""
    },
    {
        "accept.py": """from settings import resolve
assert resolve([],{}, {})=={'jobs':4,'color':True}
assert resolve(['--jobs','0','--no-color'],{'APP_COLOR':'n/a','APP_JOBS':'bad'},{})=={'jobs':0,'color':False}
assert resolve(['--no-color','--color'],{'APP_JOBS':' 7 '},{'jobs':5})=={'jobs':7,'color':True}
for flag in ['  FALSE ','No','OFF','0']:
    assert resolve([],{'APP_COLOR':flag},{})['color'] is False
assert resolve([],{'APP_COLOR':'yes','APP_JOBS':' '},{'jobs':0,'color':False})=={'jobs':0,'color':True}
for env in [{'APP_JOBS':'-1'},{'APP_COLOR':'maybe'},{'APP_JOBS':'1.2'}]:
    try: resolve([],env,{})
    except ValueError: pass
    else: raise AssertionError(env)
"""
    },
    {
        "cli.py": """import argparse
def parse(argv):
    p=argparse.ArgumentParser()
    p.add_argument('--jobs')
    p.add_argument('--color',action=argparse.BooleanOptionalAction)
    return p.parse_args(argv)
""",
        "settings.py": """from cli import parse
def resolve(argv,env,cfg):
    args=parse(argv)
    def get(k,d):
        x=getattr(args,k)
        return x if x is not None else (env.get('APP_'+k.upper(),'').strip() or cfg.get(k,d))
    jobs=int(get('jobs',4))
    if jobs<0: raise ValueError
    c=str(get('color',True)).strip().lower()
    if c not in ('0','1','true','false','yes','no','on','off'): raise ValueError
    return dict(jobs=jobs,color=c in ('1','true','yes','on'))
""",
    },
    "python3 test.py",
    "python3 accept.py",
    {
        "SPEC.md": """Keys: jobs (nonnegative integer, default 4), color (boolean, default true).
For each key independently use the first present value from CLI (--jobs N, --color or --no-color, last wins), environment (APP_JOBS or APP_COLOR), typed config dict, defaults.
Ignore blank env values and trim others. Env color accepts true/yes/on/1 and false/no/off/0 case-insensitively. Validate only the winning value. Invalid env or negative jobs must raise ValueError. Preserve explicit zero and false.
"""
    },
)

task(
    "pool",
    "Bounded async worker pool",
    "JavaScript",
    "Fix mapPool(items, limit, fn) to run at most limit calls concurrently, refill a slot as each finishes, and resolve in input order. Invoke fn(item,index) once per item. On a thrown error or rejected promise, stop scheduling new work and reject with the first error after other running work settles. Nonpositive or noninteger limit rejects with RangeError.",
    {
        "pool.mjs": """export async function mapPool(items,limit,fn) {
  return Promise.all(items.map(fn));
}
"""
    },
    {
        "test.mjs": """import {mapPool} from './pool.mjs';
import assert from 'node:assert/strict';
let count=0,peak=0;
const out=await mapPool([1,2,3],2,async x=>{peak=Math.max(peak,++count);await Promise.resolve();count--;return x+1});
assert.deepEqual(out,[2,3,4]); assert.equal(peak,2);
"""
    },
    {
        "accept.mjs": """import {mapPool} from './pool.mjs';
import assert from 'node:assert/strict';
const tick=()=>new Promise(r=>setImmediate(r));
for(const n of [0,-1,1.5]) await assert.rejects(mapPool([],n,x=>x),RangeError);
assert.deepEqual(await mapPool([],2,x=>x),[]);
const g=Promise.withResolvers(),seen=[];
const p=mapPool([10,11,12],2,async (x,i)=>{seen.push(i);if(!i) await g.promise;return x+i});
await tick(); assert.deepEqual(seen,[0,1,2]);g.resolve();
assert.deepEqual(await p,[10,12,14]);
const h=Promise.withResolvers(),calls=[],err=Error('broken');
let done=false;
const q=mapPool([0,1,2,3],2,async i=>{calls.push(i);if(i===0)await h.promise;else throw err}).catch(e=>{done=true;return e});
await tick();assert.equal(done,false);h.resolve();
assert.equal(await q,err); assert.deepEqual(calls,[0,1]);
await assert.rejects(mapPool([0],1,()=>{throw err}),e=>e===err);
"""
    },
    {
        "pool.mjs": """export async function mapPool(items,limit,fn){
 if(!Number.isInteger(limit)||limit<=0)throw new RangeError();
 let i=0,failed=false,error;const out=[];
 async function worker(){while(!failed&&i<items.length){
  const j=i++;
  try{out[j]=await fn(items[j],j)}catch(e){if(!failed){failed=true;error=e}}
 }}
 await Promise.all(Array.from({length:Math.min(limit,items.length)},worker));
 if(failed)throw error;return out;
}
"""
    },
    "node test.mjs",
    "node accept.mjs",
)

task(
    "stream",
    "Stream log summaries",
    "Python",
    "Replace the eager log summary with a one-pass implementation consuming the provided line iterable. Each nonblank line is a JSON record with a nonempty string service and integer status 100..599. Skip malformed rows. Return a dict keyed by service, each with integer total and errors (status >= 500). Preserve the two-module split. iter_records(lines) must yield valid original records lazily and summarize(lines) must use it.",
    {
        "records.py": """import json
def iter_records(lines):
    return [json.loads(line) for line in lines]
""",
        "summary.py": """from records import iter_records
def summarize(lines):
    rows=iter_records(lines)
    return {r['service']:len(rows) for r in rows}
""",
    },
    {
        "test.py": """from summary import summarize
assert summarize(['{"service":"api","status":201}', 'oops', '{"service":"api","status":500}'])=={'api':{'total':2,'errors':1}}
"""
    },
    {
        "accept.py": """import json
from records import iter_records
from summary import summarize
def stream():
    yield ''
    yield '{"service":"test","status":404,"id":1}'
    raise RuntimeError('read too far')
assert next(iter(iter_records(stream())))=={'service':'test','status':404,'id':1}
rows=[None,0,{},[],{'service':5,'status':500},{'service':'','status':200}]
rows += [dict(service='web',status=i) for i in (True,99,100,499,500,599,600,500.0,'500')]
rows.append(dict(service='api',status=500))
assert summarize(map(json.dumps,rows))=={'web':dict(total=4,errors=2),'api':dict(total=1,errors=1)}
assert summarize(iter(()))=={}
"""
    },
    {
        "records.py": """import json
def iter_records(lines):
    for line in lines:
        try: r=json.loads(line)
        except ValueError: continue
        if isinstance(r,dict) and isinstance(r.get('service'),str) and r['service'] and type(r.get('status')) is int and 100<=r['status']<=599: yield r
""",
        "summary.py": """from records import iter_records
def summarize(lines):
    out={}
    for r in iter_records(lines):
        slot=out.setdefault(r['service'],dict(total=0,errors=0))
        slot['total']+=1
        slot['errors']+=r['status']>=500
    return out
""",
    },
    "python3 test.py",
    "python3 accept.py",
)

task(
    "release",
    "Diagnose release failures",
    "JavaScript",
    "The release chooser sometimes picks an older release or a preview. Diagnose this from the repository and fix the implementation. Follow the contract in RELEASE.md. Keep the existing exported function names.",
    {
        "version.mjs": """export function compare(a,b){ return a.localeCompare(b); }
""",
        "select.mjs": """import {compare} from './version.mjs';
export function latest(versions){ return versions.sort(compare).at(-1) }
""",
    },
    {
        "test.mjs": """import {latest} from './select.mjs';
import assert from 'node:assert/strict';
assert.equal(latest(['1.9.0','1.10.0']),'1.10.0');
"""
    },
    {
        "accept.mjs": """import {latest} from './select.mjs';
import {compare} from './version.mjs';
import assert from 'node:assert/strict';
assert.equal(latest([]),null);
assert.equal(latest(['3.0.1-rc','2.0','01.4.5','2.10.0+ci','1.4.5','3.0.1x']),'1.4.5');
assert.equal(latest(['01.0.0','v1.0.0','3.4.5-rc.2']),null);
const list=Object.freeze(['v2.9.0','1.0.0','v2.10.0','2.10.0']);
assert.equal(latest(list,{allowV:true}),'v2.10.0');
assert.equal(latest(list),'2.10.0');
assert.equal(latest(['v0.0.0'],{allowV:true}),'v0.0.0');
assert.equal(compare('v3.1.2','3.1.2'),0);
assert.ok(compare('1.9.15','1.10.2')<0);
assert.ok(compare('9007199254740993.0.0','9007199254740992.0.0')>0);
"""
    },
    {
        "version.mjs": """export function compare(a,b){
 const parts=x=>x.replace(/^v/,'').split('.').map(BigInt);
 const x=parts(a),y=parts(b);
 for(let i=0;i<3;i++)if(x[i]!==y[i])return x[i]>y[i]?1:-1;
 return 0;
}
""",
        "select.mjs": r"""import {compare} from './version.mjs';
export function latest(versions,{allowV=false}={}){
 let best=null;
 for(const v of versions){
  if((allowV||!v.startsWith('v')) && /^v?(0|[1-9]\d*)(\.(0|[1-9]\d*)){2}$/.test(v)
     && (best===null||compare(v,best)>0))best=v;
 }
 return best;
}
""",
    },
    "node test.mjs",
    "node accept.mjs",
    {
        "RELEASE.md": """latest(versions, {allowV=false}={}) returns the highest valid stable release string, or null if none. Never mutate the input. Return the earliest original spelling on ties.
Valid strings have exactly three unsigned decimal components separated by dots. No leading zeros except the number zero. No whitespace, previews or build metadata. A single lowercase v prefix is allowed only if allowV is true.
compare(a,b) receives valid strings with or without the v prefix, ignores the prefix, and returns a negative, zero or positive number comparing major, minor, patch in order. Components have arbitrary precision.
"""
    },
)
