from pathlib import Path
from http.server import ThreadingHTTPServer
from datetime import datetime,timezone
import os,sys,sqlite3,subprocess,tempfile,threading,secrets,json,hashlib,uuid
root=Path(sys.argv[1]).resolve(); artifact=Path(sys.argv[2]).resolve(); artifact.mkdir(parents=True,exist_ok=True); orig_home=Path.home(); home=Path(tempfile.mkdtemp(prefix='isolated-mairon-proof-')); assert home!=orig_home; os.environ['HOME']=str(home); os.umask(0o077); state=home/'state';state.mkdir(); messages=home/'Library/Messages';messages.mkdir(parents=True); db=messages/'chat.db'; os.environ['PROOF_DB']=str(db); os.environ['PROOF_SINK']=str(artifact/'terminal-sink-log.jsonl'); peer='proof@fixture.invalid'; os.environ['PROOF_PEER']=peer
sys.path.insert(0,str(root/'scripts')); import mairon_chat
import importlib.util
spec=importlib.util.spec_from_file_location('mairon_desktop_real',root/'mairon/desktop/server.py'); desktop=importlib.util.module_from_spec(spec);spec.loader.exec_module(desktop)
with sqlite3.connect(db) as c:
 c.executescript('''CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT, service_name TEXT, style INTEGER);
 CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
 CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT,text TEXT,attributedBody BLOB,is_from_me INTEGER,service TEXT,handle_id INTEGER,date INTEGER,thread_originator_guid TEXT,cache_has_attachments INTEGER,date_edited INTEGER,date_retracted INTEGER,associated_message_type INTEGER,associated_message_guid TEXT, associated_message_emoji TEXT);
 CREATE TABLE chat_message_join (chat_id INTEGER,message_id INTEGER);
 CREATE TABLE attachment (ROWID INTEGER PRIMARY KEY,transfer_name TEXT,filename TEXT,mime_type TEXT,total_bytes INTEGER);
 CREATE TABLE message_attachment_join (message_id INTEGER,attachment_id INTEGER);''')
 c.execute('INSERT INTO chat VALUES (1,?,?,?,45)',('isolated-only-chat',peer,'iMessage')); c.execute('INSERT INTO handle VALUES (1,?)',(peer,));
 for i in range(3):
  c.execute("INSERT INTO message(ROWID,guid,text,is_from_me,service,handle_id,date) VALUES(?,?,?,0,'iMessage',1,?)",(i+1,f'fixture-open-{i}',f'Seeded disposable transcript {i+1}',int((datetime.now(timezone.utc).timestamp()-978307200-10+i)*1e9))); c.execute('INSERT INTO chat_message_join VALUES(1,?)',(i+1,))
sink=home/'accept-only-test-sink'; sink.write_text('''#!/usr/bin/env python3
import sys,os,sqlite3,re,json,time
args=sys.argv[1:]
if args[:5]!=['send','--chat-id','1','--service','imessage'] or len(args)!=7 or args[5]!='--text': sys.exit(44)
body=args[6]; wanted=('fixture root for isolated browser proof', 'fixture thread retry after local storage failure')
matched=next((v for v in wanted if body.endswith(v)),None)
if matched is None: sys.exit(45)
with open(os.environ['PROOF_SINK'],'a') as log:
 log.write(json.dumps({'kind':'isolated-command-only-sink','text':matched,'external':False})+'\\n')
if matched!=wanted[0]: sys.exit(0)
with sqlite3.connect(os.environ['PROOF_DB']) as c:
 offset=int((time.time()-978307200)*1e9)
 rows=[('proof-root',body,1,None),('proof-clipped','Clipped reply: '+('\\u200b'*21836)+' https://fixture.invalid/example-an-overlong-url-that-is-clipped-at-the-tail',0,'proof-root'),('proof-complete','Complete reply: https://fixture.invalid/complete',0,'proof-root')]
 for i,(guid,text,own,parent) in enumerate(rows):
  cur=c.execute("INSERT INTO message(guid,text,is_from_me,service,handle_id,date,thread_originator_guid) VALUES(?,?,?,'iMessage',1,?,?)",(guid,text,own,offset+i*100000000,parent));c.execute('INSERT INTO chat_message_join VALUES(1,?)',(cur.lastrowid,))
''');sink.chmod(0o700); bearer=secrets.token_hex(32); handler=mairon_chat.create_handler(state,bearer,peer,executable=str(sink),database=db,attachment_root=home/'attachments'); secondary_root=home/'alternate-state';secondary_root.mkdir(); changed=mairon_chat.create_handler(secondary_root,bearer,'changed@fixture.invalid',executable=str(sink),database=db,attachment_root=home/'attachments');
def dispatch_fixture_connection(request, client, server):
    target=changed if (artifact/'fixture-route-revision-changed').exists() else handler
    return target(request,client,server)
bridge=ThreadingHTTPServer(('127.0.0.1',0),dispatch_fixture_connection); threading.Thread(target=bridge.serve_forever,daemon=True).start(); dist=root/'mairon/desktop/dist'; app=desktop.create_handler(dist,bearer,'https://127.0.0.1:1',secrets.token_hex(32),chat_port=bridge.server_port,cmux_config_path=home/'disabled-cmux.json'); srv=ThreadingHTTPServer(('127.0.0.1',0),app);
h=lambda b:hashlib.sha256(b).hexdigest(); product=subprocess.check_output(['git','-C',root,'rev-parse','HEAD']).decode().strip(); assets={str(f.relative_to(dist)):{'sha256':h(f.read_bytes()),'bytes':f.stat().st_size} for f in sorted(dist.rglob('*')) if f.is_file()}; (artifact/'server-receipt.json').write_text(json.dumps({'started_at_utc':datetime.now(timezone.utc).isoformat(),'product_head':product,'launcher_sha256':h(Path(__file__).read_bytes()),'source_desktop_server_sha256':h((root/'mairon/desktop/server.py').read_bytes()),'source_bridge_sha256':h((root/'scripts/mairon_chat.py').read_bytes()),'served_assets':assets,'web_port':srv.server_port,'real_database':'disposable SQLite matching ThreadReader schema, actual backend query and clipping; no real Inbox','terminal_transport':'allowlisted isolated sink only, backed by local transcript inserts, no actual Messages or peer','bound_host':'127.0.0.1'},indent=2)+'\n'); print(srv.server_port,flush=True); srv.serve_forever()
