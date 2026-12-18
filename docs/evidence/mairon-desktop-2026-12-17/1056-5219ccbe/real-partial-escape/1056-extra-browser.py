from pathlib import Path
from datetime import datetime,timezone
import sys,os,subprocess,time,json,hashlib
from playwright.sync_api import sync_playwright
root=Path(sys.argv[1]).resolve(); a=Path(sys.argv[2]).resolve(); side=sys.argv[3]; a.mkdir(parents=True,exist_ok=True); here=Path(__file__).resolve(); srv_log=(a/'server.log').open('wb'); command=[sys.executable,str(here.with_name('1056-extra-server.py')),str(root),str(a)]; s=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=srv_log); port=int(s.stdout.readline().strip()); url=f'http://127.0.0.1:{port}/'; tests=[]
try:
 with sync_playwright() as pw:
  chrome=pw.chromium.launch(executable_path='/usr/bin/google-chrome',headless=False,args=['--disable-gpu']); ctx=chrome.new_context(service_workers='block',viewport={'width':1440,'height':900}); page=ctx.new_page(); page.set_default_timeout(13000); outside=[]
  def route(bound):
   if not bound.request.url.startswith(url):outside.append(bound.request.url);bound.abort()
   else:bound.continue_()
  ctx.route('**/*',route); page.goto(url); page.get_by_role('button',name='Chat',exact=True).click(); main=page.locator('textarea.chat-composer__input'); main.fill('fixture root for isolated browser proof'); page.get_by_role('button',name='Send message',exact=True).click()
  root_row=page.locator('[data-testid="thread-item"][data-guid="proof-root"]'); root_row.wait_for()
  main.fill('fixture selected main target for Escape'); page.get_by_role('button',name='Send message',exact=True).click(); reply=page.get_by_role('button',name='Reply to sent message'); reply.wait_for(timeout=5000); reply.click(); page.locator('.chat-composer .chat-quote__text').get_by_text('fixture selected main target for Escape',exact=True).wait_for(timeout=3500)
  quote=page.locator('[data-testid="thread-item"][data-guid="partial-child-b"]').get_by_test_id('thread-quote'); quote.scroll_into_view_if_needed(); quote.focus(); main.fill('Main draft retained through Escape'); quote.focus()
  assert page.locator('[data-guid="partial-original"]').count()==0; dialog=page.get_by_test_id('thread-view'); scroller="""() => {let e=document.querySelector('[data-testid=thread-item]'); while(e && e!==document.body){const s=getComputedStyle(e);if(/(auto|scroll)/.test(s.overflowY)&&e.scrollHeight>e.clientHeight)return e.scrollTop;e=e.parentElement;}return null;}"""; position=page.evaluate(scroller); assert position is not None
  timeline={}; record_start=datetime.now(timezone.utc).isoformat(); onset=time.monotonic(); mark=lambda event: timeline.__setitem__(event,round(time.monotonic()-onset,3)); cmd=['/usr/bin/ffmpeg','-y','-hide_banner','-loglevel','error','-f','x11grab','-framerate','20','-video_size','1440x1060','-i',os.environ['DISPLAY'],'-an','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',str(a/'raw.mp4')]; fflog=(a/'capture-stderr.txt').open('wb'); rec=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=fflog)
  try:
   page.wait_for_timeout(850)
   quote.scroll_into_view_if_needed(); quote.focus(); position=page.evaluate(scroller); assert position is not None
   if side=='base':
    assert quote.is_disabled(); assert dialog.count()==0; tests.append('outside-page quote in exact base is disabled; no thread panel'); page.wait_for_timeout(2200)
   else:
    page.keyboard.press('Enter'); dialog.wait_for(); mark('partial opened'); assert dialog.get_by_text("The start of this thread isn't loaded here.",exact=False).count(); assert dialog.get_by_role('button',name='Send reply').is_disabled(); assert '2 loaded replies' in dialog.inner_text(); tests.append('real server response shows two loaded partial replies and no send target'); page.wait_for_timeout(1400)
    page.keyboard.press('Escape'); dialog.wait_for(state='detached'); mark('Escape returned'); print(json.dumps({'focus':quote.evaluate('el=>el===document.activeElement'),'position_before':position,'position_after':page.evaluate(scroller),'draft_matches':main.input_value()=='Main draft retained through Escape'}),flush=True); assert quote.evaluate('el=>el===document.activeElement'), 'focus'; assert page.evaluate(scroller)==position, 'scroll'; assert main.input_value()=='Main draft retained through Escape', 'draft'; assert page.locator('.chat-composer .chat-quote__text').inner_text()=='fixture selected main target for Escape', 'selected main quote'; saved=page.evaluate("() => JSON.parse(localStorage.getItem('mairon.desktop.composer.v1')).quotes.instinct"); assert saved['kind']=='message_id' and saved['text']=='fixture selected main target for Escape'; tests.append('Escape returned focus to exact triggering quote, kept main scroll '+str(position)+', and preserved distinct main editor draft and the real persisted selected message_id quote'); page.wait_for_timeout(1400)
   assert not outside; tests.append('browser made no requests off isolated loopback');
  finally:
   if rec.poll() is None: rec.stdin.write(b'q\n');rec.stdin.flush()
   assert rec.wait(timeout=10)==0; fflog.close()
  chrome.close()
 finally_time=datetime.now(timezone.utc).isoformat(); h=lambda b:hashlib.sha256(b).hexdigest(); (a/'capture-receipt.json').write_text(json.dumps({'side':side,'start_utc':record_start,'end_utc':finally_time,'browser_driver_sha256':h(here.read_bytes()),'server_command':command,'capture_command':cmd,'viewport':[1440,900],'original_mp4_sha256':h((a/'raw.mp4').read_bytes()),'assertions':tests,'time_from_capture_launch_to_browser_events_seconds':timeline,'terminal_sink_records':len((a/'terminal-sink-log.jsonl').read_text().splitlines())},indent=2)+'\n');print(side,tests)
finally:
 s.terminate();s.wait(timeout=5);srv_log.close()
