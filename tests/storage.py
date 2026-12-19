import sqlite3, json, hashlib
from pathlib import Path

db=sqlite3.connect(":memory:")
db.executescript(Path("contracts/schema.sql").read_text())
q=db.execute
def denied(sql):
    try:
        q(sql)
    except sqlite3.IntegrityError:
        return
    raise AssertionError(sql)

def request(body):
    digest=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    old=q("select digest,response from request where (t,s,actor,op,k)=('t','A','u','batch','k')").fetchone()
    if old:
        return old[1] if old[0]==digest else 409
    q("insert into request values('t','A','u','batch','k',?,'b')",(digest,))
    return 'b'
assert request({"v":1})==request({"v":1})=="b" and request({"v":2})==409

for s in "ABCDE":
    for h in ("src",s):
        q("insert into rights values('t',?,?,'proof',2000000000000,0)",(s,h))
    snap=json.dumps(dict(requiredSlots=["photo"],bindings=[dict(slot="photo",assetHash=s)]))
    q("insert into revision values('t',?,'i',1,'src','v',?)",(s,snap))
    q("insert into binding values('t',?,'i',1,'photo',?)",(s,s))
    q("insert into confirmation values('t',?,'i',1,'user','play')",(s,))
    q("insert into attempt values('t',?,'a','b','i',1,null,'queued',null,'tr')",(s,))
denied("insert into binding values('t','A','i',1,'other','A')")
denied("update binding set asset='src'")
denied("delete from binding")
denied("update revision set snapshot='{}'")
denied("delete from confirmation")
denied("delete from attempt")
denied("update attempt set state='delivered'")
denied("insert into attempt values('t','A','bad','z','i',1,null,'delivered','out','tr')")
denied("insert or replace into attempt values('t','A','a','b','i',1,null,'queued',null,'tr')")
q("update attempt set state='running'")
q("update attempt set state='failed' where s='B'")
def child(id,parent):
    return f"insert into attempt values('t','B','{id}','b','i',1,'{parent}','queued',null,'tr')"
q(child("r","a"))
denied(child("r2","a"))
denied(child("r3","r"))
denied("update attempt set parent=null where id='r'")
q("update attempt set state='checking',output='out' where state='running'")
denied("insert into review values('t','A','a','wrong','auto','bot',1)")
for s in "ACDE":
    q("insert into review values('t',?,'a','out','auto','bot',1)",(s,))
denied("insert into review values('t','A','a','out','human','bot',1)")
denied("update attempt set state='delivered' where s='A'")
for s in "ACDE":
    q("insert into review values('t',?,'a','out','human','qa',?)",(s,int(s!='E')))
denied("update review set ok=1")
denied("delete from review")
denied("update attempt set output='other',state='delivered' where s='D'")
q("insert into revision values('t','A','i',2,'src','v','{}')")
denied("insert into binding values('t','A','i',2,'dish','B')")
q("update rights set revoked=1 where s='C' and hash='C'")
denied("update rights set revoked=0 where s='C'")
db.commit()
q("begin immediate")
for s in "ACE":
    denied(f"update attempt set state='delivered' where s='{s}'")
q("update attempt set state='delivered' where s='D'")
db.commit()
assert q("select s from attempt where state='delivered'").fetchall()==[("D",)]
assert not q("pragma foreign_key_check").fetchall()
print("SQL OK: immutable, retries, current version, rights, dual review, delivery, replay")
for v,slots in enumerate([[],["photo"],["photo","logo"]],1):
    snapshot=json.dumps(dict(requiredSlots=["photo","logo"],
                             bindings=[dict(slot=k,assetHash="B") for k in slots]))
    q("insert into revision values('t','B','preview',?,'src','v',?)",(v,snapshot))
    for k in slots:
        q("insert into binding values('t','B','preview',?,?,'B')",(v,k))
    sign=f"insert into confirmation values('t','B','preview',{v},'owner','play{v}')"
    enqueue=f"insert into attempt values('t','B','new','batch','preview',{v},null,'queued',null,'trace')"
    if v<3:
        denied("insert into binding values('t','B','preview',%d,'logo','B')"%v)
        denied(sign)
        denied(enqueue)
    else:
        q(sign)
        q(enqueue)
q("update attempt set state='running' where id='new'")
q("insert into revision values('t','B','i',2,'src','v','{}')")
denied("update attempt set state='running' where id='r'")
print("empty and partial preview, completed revision and execution gate OK")
