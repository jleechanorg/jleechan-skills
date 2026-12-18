from pathlib import Path
from datetime import datetime,timezone
import sys,os,subprocess,time,json,hashlib
from playwright.sync_api import sync_playwright
root=Path(sys.argv[1]).resolve(); a=Path(sys.argv[2]).resolve(); side=sys.argv[3]; a.mkdir(parents=True,exist_ok=True); here=Path(__file__).resolve(); srv_log=(a/'server.log').open('wb'); command=[sys.executable,str(here.with_name('1056-revision-server.py')),str(root),str(a)]; s=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=srv_log); port=int(s.stdout.readline().strip()); url=f'http://127.0.0.1:{port}/'; tests=[]
try:
 with sync_playwright() as pw:
  chrome=pw.chromium.launch(executable_path='/usr/bin/google-chrome',headless=False,args=['--disable-gpu']); ctx=chrome.new_context(service_workers='block',viewport={'width':1440,'height':900}); page=ctx.new_page(); page.set_default_timeout(13000); outside=[]; operations=[]
  def note(req):
   if req.url==url+'v1/chat' and req.method=='POST': operations.append((req.post_data_json or {}).get('op'))
  page.on('request',note)
  def route(bound):
   if not bound.request.url.startswith(url):outside.append(bound.request.url);bound.abort()
   else:bound.continue_()
  ctx.route('**/*',route); page.goto(url); page.get_by_role('button',name='Chat',exact=True).click(); main=page.locator('textarea.chat-composer__input'); main.fill('fixture root for isolated browser proof'); page.get_by_role('button',name='Send message',exact=True).click(); clip_row=page.locator('[data-testid="thread-item"][data-guid="proof-clipped"]'); clip_row.wait_for(); quote=clip_row.get_by_test_id('thread-quote'); quote.scroll_into_view_if_needed(); quote.focus(); text=clip_row.locator('.chat-message__text'); assert text.inner_text().strip().endswith('…') and text.locator('a').count()==0; main.fill('Main composer draft stays put'); quote.focus();
  timeline={}; record_start=datetime.now(timezone.utc).isoformat(); onset=time.monotonic(); mark=lambda event: timeline.__setitem__(event,round(time.monotonic()-onset,3)); cmd=['/usr/bin/ffmpeg','-y','-hide_banner','-loglevel','error','-f','x11grab','-framerate','20','-video_size','1440x1060','-i',os.environ['DISPLAY'],'-an','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',str(a/'raw.mp4')]; fflog=(a/'capture-stderr.txt').open('wb'); rec=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=fflog)
  try:
   page.wait_for_timeout(850);page.keyboard.press('Enter'); dialog=page.get_by_test_id('thread-view'); dialog.wait_for(); mark('thread opened'); box=dialog.get_by_label('Reply in thread'); written='Typed draft before the destination revision changed'; box.fill(written); assert box.input_value()==written and not dialog.get_by_role('button',name='Send reply').is_disabled();
   # Switch only the actual loopback relay's private destination selection.
   # No frontend fixture responses, no setting history or UI state directly.
   (a/'fixture-route-revision-changed').touch(exist_ok=False); mark('isolated actual relay destination changed'); page.get_by_role('button',name='Refresh destinations').dispatch_event('click'); send=dialog.get_by_role('button',name='Send reply'); page.wait_for_function("() => document.querySelector('[data-testid=thread-view] button[type=submit]')?.disabled",timeout=18500); page.wait_for_timeout(350)
   observed={'visible_draft':box.input_value(),'read_only':box.evaluate('el=>el.readOnly'),'selectable':box.is_enabled(),'send_disabled':send.is_disabled(),'sink_records':len((a/'terminal-sink-log.jsonl').read_text().splitlines())}; print(json.dumps(observed),flush=True)
   expect={'visible_draft':written if side=='after' else '', 'read_only':side=='after','selectable':side=='after','send_disabled':True,'sink_records':1}; assert observed==expect; mark('surviving draft state checked'); tests.append('real relay reports changed destination revision; view state: '+json.dumps(observed)); page.wait_for_timeout(1250); page.keyboard.press('Escape'); dialog.wait_for(state='detached'); mark('Escape returns to main draft'); assert main.input_value()=='Main composer draft stays put'; assert operations.count('send')==1; tests.append('Escape leaves main editor unchanged, exactly one real loopback send request for setup (no thread send)'); assert not outside; page.wait_for_timeout(1200)
  finally:
   if rec.poll() is None: rec.stdin.write(b'q\n');rec.stdin.flush()
   assert rec.wait(timeout=10)==0; fflog.close()
  chrome.close()
 finally_time=datetime.now(timezone.utc).isoformat(); h=lambda b:hashlib.sha256(b).hexdigest(); (a/'capture-receipt.json').write_text(json.dumps({'side':side,'start_utc':record_start,'end_utc':finally_time,'browser_driver_sha256':h(here.read_bytes()),'server_command':command,'capture_command':cmd,'viewport':[1440,900],'original_mp4_sha256':h((a/'raw.mp4').read_bytes()),'assertions':tests,'observed_chat_operations':operations,'time_from_capture_launch_to_browser_events_seconds':timeline,'terminal_sink_records':len((a/'terminal-sink-log.jsonl').read_text().splitlines())},indent=2)+'\n');print(side,tests)
finally:
 s.terminate();s.wait(timeout=5);srv_log.close()
