from pathlib import Path
from datetime import datetime,timezone
import sys,os,subprocess,time,json,hashlib
from playwright.sync_api import sync_playwright
root=Path(sys.argv[1]).resolve(); a=Path(sys.argv[2]).resolve(); side=sys.argv[3]; a.mkdir(parents=True,exist_ok=True); here=Path(__file__).resolve(); srv_log=(a/'server.log').open('wb'); command=[sys.executable,str(here.with_name('1056-real-server.py')),str(root),str(a)]; s=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=srv_log); port=int(s.stdout.readline().strip()); url=f'http://127.0.0.1:{port}/'; tests=[]
try:
 with sync_playwright() as pw:
  chrome=pw.chromium.launch(executable_path='/usr/bin/google-chrome',headless=False,args=['--disable-gpu']); ctx=chrome.new_context(service_workers='block',viewport={'width':1440,'height':900}); page=ctx.new_page(); page.set_default_timeout(13000); outside=[]
  def route(bound):
   if not bound.request.url.startswith(url):outside.append(bound.request.url);bound.abort()
   else:bound.continue_()
  ctx.route('**/*',route); page.goto(url); page.get_by_role('button',name='Chat',exact=True).click(); main=page.locator('textarea.chat-composer__input'); main.fill('fixture root for isolated browser proof'); page.get_by_role('button',name='Send message',exact=True).click(); clip_row=page.locator('[data-testid="thread-item"][data-guid="proof-clipped"]'); clip_row.wait_for(); quote=clip_row.get_by_test_id('thread-quote'); quote.scroll_into_view_if_needed(); quote.focus(); text=clip_row.locator('.chat-message__text'); assert text.inner_text().strip().endswith('…') and text.locator('a').count()==0; main.fill('Main composer draft stays put'); quote.focus();
  timeline={}; record_start=datetime.now(timezone.utc).isoformat(); onset=time.monotonic(); mark=lambda event: timeline.__setitem__(event,round(time.monotonic()-onset,3)); cmd=['/usr/bin/ffmpeg','-y','-hide_banner','-loglevel','error','-f','x11grab','-framerate','20','-video_size','1440x1060','-i',os.environ['DISPLAY'],'-an','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p',str(a/'raw.mp4')]; fflog=(a/'capture-stderr.txt').open('wb'); rec=subprocess.Popen(cmd,stdin=subprocess.PIPE,stderr=fflog)
  try:
   page.wait_for_timeout(900);page.keyboard.press('Enter'); mark('quote opened or navigated'); dialog=page.get_by_test_id('thread-view')
   if side=='base':
    page.wait_for_timeout(500); assert dialog.count()==0; assert page.get_by_text('fixture root for isolated browser proof',exact=True).count()>=1; tests.append('real server: quote returns to original transcript, no thread panel');page.wait_for_timeout(2600)
   else:
    dialog.wait_for(); clip=dialog.locator('[data-guid="proof-clipped"] .thread-view__text'); assert clip.inner_text().endswith('…') and clip.locator('a').count()==0; assert dialog.locator('[data-guid="proof-complete"]').locator('a').count()==1; tests.append('real SQLite clip shows ellipsis/plain text in panel and complete URL still links');page.wait_for_timeout(1100)
    if side in ('prior','after'):
     probe='fixture thread retry after local storage failure'; box=dialog.get_by_label('Reply in thread');box.fill(probe);page.evaluate('''text => { const original=Storage.prototype.setItem; window.failureCount=0; Storage.prototype.setItem=function(k,v){ if(k==='mairon.desktop.chat.v1' && !window.failureCount && Object.values(JSON.parse(v)).flat().some(t=>t.text===text && t.state==='sending')){window.failureCount++;throw new DOMException('isolated test only','QuotaExceededError')} return original.call(this,k,v); }}''',probe); dialog.get_by_role('button',name='Send reply').click(); dialog.get_by_role('status').filter(has_text='Nothing was sent.' if side=='after' else 'The reply was not confirmed.').wait_for(); mark('durable reservation refused'); assert page.evaluate('window.failureCount')==1 and box.input_value()==probe; assert len((a/'terminal-sink-log.jsonl').read_text().splitlines())==1; page.wait_for_timeout(1100); dialog.get_by_role('button',name='Back').click(); dialog.wait_for(state='detached'); sendnow=page.get_by_role('button',name='Send now',exact=True); assert sendnow.count()==(0 if side=='after' else 1);
     if side=='prior': sendnow.scroll_into_view_if_needed(); assert sendnow.is_visible()
     mark('dismissed; ordinary retry control measured'); tests.append('real server: failed durable reservation made zero send; ordinary retry control '+('absent' if side=='after' else 'present on prior'));page.wait_for_timeout(1100);
     if side=='after':
      quote.click();dialog.wait_for();assert box.input_value()==probe; dialog.get_by_role('button',name='Send reply').click();dialog.get_by_role('status').filter(has_text='Reply sent to the thread.').wait_for(); assert len((a/'terminal-sink-log.jsonl').read_text().splitlines())==2; mark('one explicit retry accepted by isolated sink'); tests.append('real endpoint accepted exactly one explicit retry to safe terminal sink');page.wait_for_timeout(1100)
   assert not outside; tests.append('browser made no requests off isolated loopback'); page.wait_for_timeout(650)
  finally:
   if rec.poll() is None: rec.stdin.write(b'q\n');rec.stdin.flush()
   assert rec.wait(timeout=10)==0; fflog.close()
  chrome.close()
 finally_time=datetime.now(timezone.utc).isoformat(); h=lambda b:hashlib.sha256(b).hexdigest(); (a/'capture-receipt.json').write_text(json.dumps({'side':side,'start_utc':record_start,'end_utc':finally_time,'browser_driver_sha256':h(here.read_bytes()),'server_command':command,'capture_command':cmd,'viewport':[1440,900],'original_mp4_sha256':h((a/'raw.mp4').read_bytes()),'assertions':tests,'time_from_capture_launch_to_browser_events_seconds':timeline,'terminal_sink_records':len((a/'terminal-sink-log.jsonl').read_text().splitlines())},indent=2)+'\n');print(side,tests)
finally:
 s.terminate();s.wait(timeout=5);srv_log.close()
