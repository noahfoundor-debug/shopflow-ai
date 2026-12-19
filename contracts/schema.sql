PRAGMA recursive_triggers=ON;
PRAGMA foreign_keys=ON;
CREATE TABLE rights(t TEXT,s TEXT,hash TEXT,proof TEXT NOT NULL,expires INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(t,s,hash)) WITHOUT ROWID;
CREATE TABLE revision(t TEXT,s TEXT,item TEXT,v INTEGER,source TEXT NOT NULL,template_version TEXT NOT NULL,snapshot TEXT NOT NULL CHECK(json_valid(snapshot)),PRIMARY KEY(t,s,item,v),FOREIGN KEY(t,s,source) REFERENCES rights) WITHOUT ROWID;
CREATE TABLE binding(t TEXT,s TEXT,item TEXT,v INTEGER,slot TEXT,asset TEXT NOT NULL,PRIMARY KEY(t,s,item,v,slot),FOREIGN KEY(t,s,item,v) REFERENCES revision,FOREIGN KEY(t,s,asset) REFERENCES rights) WITHOUT ROWID;
CREATE TABLE confirmation(t TEXT,s TEXT,item TEXT,v INTEGER,actor TEXT NOT NULL,play TEXT NOT NULL,PRIMARY KEY(t,s,item,v),FOREIGN KEY(t,s,item,v) REFERENCES revision) WITHOUT ROWID;
CREATE TABLE request(t TEXT,s TEXT,actor TEXT,op TEXT,k TEXT,digest TEXT NOT NULL,response TEXT NOT NULL,PRIMARY KEY(t,s,actor,op,k)) WITHOUT ROWID;
CREATE TABLE attempt(t TEXT,s TEXT,id TEXT,batch TEXT NOT NULL,item TEXT NOT NULL,v INTEGER NOT NULL,parent TEXT,state TEXT NOT NULL,output TEXT,trace TEXT NOT NULL,UNIQUE(t,s,parent),UNIQUE(t,s,id,output),PRIMARY KEY(t,s,id),UNIQUE(t,s,id,batch,item,v),FOREIGN KEY(t,s,item,v) REFERENCES confirmation,FOREIGN KEY(t,s,parent,batch,item,v) REFERENCES attempt(t,s,id,batch,item,v)) WITHOUT ROWID;
CREATE TABLE audit(t TEXT,s TEXT,event TEXT,actor TEXT NOT NULL,trace TEXT NOT NULL,at_ms INTEGER NOT NULL,action TEXT NOT NULL,PRIMARY KEY(t,s,event)) WITHOUT ROWID;
CREATE INDEX queue ON attempt(state,t,s,batch);

CREATE UNIQUE INDEX root ON attempt(t,s,batch,item) WHERE parent IS NULL;
CREATE TABLE review(t TEXT,s TEXT,id TEXT,output TEXT,kind TEXT CHECK(kind IN ('auto','human')),actor TEXT NOT NULL,ok INTEGER NOT NULL CHECK(ok IN (0,1)),PRIMARY KEY(t,s,id,kind),FOREIGN KEY(t,s,id,output) REFERENCES attempt(t,s,id,output)) WITHOUT ROWID;
CREATE VIEW eligible AS SELECT r.* FROM revision r
WHERE v=(SELECT max(v) FROM revision x WHERE (x.t,x.s,x.item)=(r.t,r.s,r.item))
AND json_type(r.snapshot,'$.requiredSlots')='array'
AND json_type(r.snapshot,'$.bindings')='array'
AND json_array_length(r.snapshot,'$.bindings')=(SELECT count(*) FROM binding b
 WHERE (b.t,b.s,b.item,b.v)=(r.t,r.s,r.item,r.v))
AND NOT EXISTS(SELECT 1 FROM json_each(r.snapshot,'$.requiredSlots') slot
 WHERE slot.type<>'text' OR NOT EXISTS(SELECT 1 FROM binding b
 WHERE (b.t,b.s,b.item,b.v,b.slot)=(r.t,r.s,r.item,r.v,slot.value)))
AND EXISTS(SELECT 1 FROM binding b WHERE (b.t,b.s,b.item,b.v)=(r.t,r.s,r.item,r.v))
AND NOT EXISTS(SELECT 1 FROM rights g WHERE (g.t,g.s)=(r.t,r.s) AND
(g.hash=r.source OR g.hash IN (SELECT asset FROM binding b WHERE (b.t,b.s,b.item,b.v)=(r.t,r.s,r.item,r.v)))
AND (g.revoked<>0 OR typeof(g.expires)<>'integer' OR g.expires<=CAST(strftime('%s','now') AS INTEGER)*1000+CAST(substr(strftime('%f','now'),4) AS INTEGER) OR trim(g.proof)=''));
CREATE TRIGGER guard_revision_DELETE BEFORE DELETE ON revision
WHEN 1
BEGIN SELECT RAISE(ABORT,'revision DELETE denied'); END;
CREATE TRIGGER guard_revision_UPDATE BEFORE UPDATE ON revision
WHEN 1
BEGIN SELECT RAISE(ABORT,'revision UPDATE denied'); END;
CREATE TRIGGER guard_binding_DELETE BEFORE DELETE ON binding
WHEN 1
BEGIN SELECT RAISE(ABORT,'binding DELETE denied'); END;
CREATE TRIGGER guard_binding_UPDATE BEFORE UPDATE ON binding
WHEN 1
BEGIN SELECT RAISE(ABORT,'binding UPDATE denied'); END;
CREATE TRIGGER guard_confirmation_DELETE BEFORE DELETE ON confirmation
WHEN 1
BEGIN SELECT RAISE(ABORT,'confirmation DELETE denied'); END;
CREATE TRIGGER guard_confirmation_UPDATE BEFORE UPDATE ON confirmation
WHEN 1
BEGIN SELECT RAISE(ABORT,'confirmation UPDATE denied'); END;
CREATE TRIGGER guard_request_DELETE BEFORE DELETE ON request
WHEN 1
BEGIN SELECT RAISE(ABORT,'request DELETE denied'); END;
CREATE TRIGGER guard_request_UPDATE BEFORE UPDATE ON request
WHEN 1
BEGIN SELECT RAISE(ABORT,'request UPDATE denied'); END;
CREATE TRIGGER guard_attempt_DELETE BEFORE DELETE ON attempt
WHEN 1
BEGIN SELECT RAISE(ABORT,'attempt DELETE denied'); END;
CREATE TRIGGER guard_audit_DELETE BEFORE DELETE ON audit
WHEN 1
BEGIN SELECT RAISE(ABORT,'audit DELETE denied'); END;
CREATE TRIGGER guard_audit_UPDATE BEFORE UPDATE ON audit
WHEN 1
BEGIN SELECT RAISE(ABORT,'audit UPDATE denied'); END;
CREATE TRIGGER guard_rights_DELETE BEFORE DELETE ON rights
WHEN 1
BEGIN SELECT RAISE(ABORT,'rights DELETE denied'); END;
CREATE TRIGGER guard_review_DELETE BEFORE DELETE ON review
WHEN 1
BEGIN SELECT RAISE(ABORT,'review DELETE denied'); END;
CREATE TRIGGER guard_review_UPDATE BEFORE UPDATE ON review
WHEN 1
BEGIN SELECT RAISE(ABORT,'review UPDATE denied'); END;
CREATE TRIGGER guard_rights_UPDATE BEFORE UPDATE ON rights
WHEN (NEW.t,NEW.s,NEW.hash,NEW.proof,NEW.expires) IS NOT (OLD.t,OLD.s,OLD.hash,OLD.proof,OLD.expires) OR NEW.revoked<>1
BEGIN SELECT RAISE(ABORT,'rights UPDATE denied'); END;
CREATE TRIGGER guard_revision_INSERT BEFORE INSERT ON revision
WHEN NEW.v<>1+coalesce((SELECT max(v) FROM revision WHERE (t,s,item)=(NEW.t,NEW.s,NEW.item)),0)
BEGIN SELECT RAISE(ABORT,'revision INSERT denied'); END;
CREATE TRIGGER guard_binding_INSERT BEFORE INSERT ON binding
WHEN NOT EXISTS(SELECT 1 FROM revision r,json_each(r.snapshot,'$.bindings') j
 WHERE (r.t,r.s,r.item,r.v)=(NEW.t,NEW.s,NEW.item,NEW.v)
 AND json_extract(j.value,'$.slot')=NEW.slot AND json_extract(j.value,'$.assetHash')=NEW.asset)
OR EXISTS(SELECT 1 FROM confirmation WHERE (t,s,item,v)=(NEW.t,NEW.s,NEW.item,NEW.v))
BEGIN SELECT RAISE(ABORT,'binding INSERT denied'); END;
CREATE TRIGGER guard_confirmation_INSERT BEFORE INSERT ON confirmation
WHEN NOT EXISTS(SELECT 1 FROM eligible WHERE (t,s,item,v)=(NEW.t,NEW.s,NEW.item,NEW.v))
BEGIN SELECT RAISE(ABORT,'confirmation INSERT denied'); END;
CREATE TRIGGER guard_attempt_INSERT BEFORE INSERT ON attempt
WHEN NOT EXISTS(SELECT 1 FROM eligible WHERE (t,s,item,v)=(NEW.t,NEW.s,NEW.item,NEW.v))
OR NEW.state<>'queued' OR NEW.output IS NOT NULL
OR (NEW.parent IS NOT NULL AND NOT EXISTS(SELECT 1 FROM attempt WHERE (t,s,id)=(NEW.t,NEW.s,NEW.parent) AND state='failed'))
BEGIN SELECT RAISE(ABORT,'attempt INSERT denied'); END;
CREATE TRIGGER guard_review_INSERT BEFORE INSERT ON review
WHEN trim(NEW.actor)='' OR NOT EXISTS(SELECT 1 FROM attempt WHERE (t,s,id)=(NEW.t,NEW.s,NEW.id) AND state='checking')
OR (NEW.kind='human' AND NOT EXISTS(SELECT 1 FROM review WHERE (t,s,id)=(NEW.t,NEW.s,NEW.id) AND kind='auto' AND ok=1 AND actor<>NEW.actor))
BEGIN SELECT RAISE(ABORT,'review INSERT denied'); END;
CREATE TRIGGER guard_attempt_UPDATE BEFORE UPDATE ON attempt
WHEN (NEW.t,NEW.s,NEW.id,NEW.batch,NEW.item,NEW.v,NEW.parent,NEW.trace)
IS NOT (OLD.t,OLD.s,OLD.id,OLD.batch,OLD.item,OLD.v,OLD.parent,OLD.trace)
OR (NEW.state='running' AND NOT EXISTS(SELECT 1 FROM eligible
 WHERE (t,s,item,v)=(NEW.t,NEW.s,NEW.item,NEW.v)))
OR NOT (
 (OLD.state='queued' AND NEW.state IN ('running','cancelled') AND NEW.output IS NULL)
 OR (OLD.state='running' AND NEW.state IN ('failed','cancelled') AND NEW.output IS NULL)
 OR (OLD.state='running' AND NEW.state='checking' AND coalesce(length(trim(NEW.output)),0)>0)
 OR (OLD.state='checking' AND NEW.output IS OLD.output AND (
 NEW.state IN ('blocked','cancelled') OR (NEW.state='delivered' AND NOT (NOT EXISTS(SELECT 1 FROM eligible WHERE (t,s,item,v)=(NEW.t,NEW.s,NEW.item,NEW.v)))
 AND 2=(SELECT count(*) FROM review WHERE (t,s,id,output)=(NEW.t,NEW.s,NEW.id,NEW.output) AND ok=1)))))
BEGIN SELECT RAISE(ABORT,'attempt UPDATE denied'); END;
