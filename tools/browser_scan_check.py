"""隔离检查目录扫描网页；只读素材，不启动剪辑，也不占用正式服务的数据或端口。"""
from pathlib import Path
from contextlib import ExitStack
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from app.drama_api import create_router
from app.drama_jobs import DramaManager
from engine.drama import fingerprint
from engine.drama_render import save_json
from engine.drama_tools import build_drama_tools
from browser_support import node_binary


def main():
    directory = Path(sys.argv[1]).resolve(strict=True)
    out = BASE / 'probe_frames/drama/naming-fix'
    out.mkdir(parents=True, exist_ok=True)
    before = [fingerprint(p) for p in sorted(directory.iterdir()) if p.is_file()]
    with tempfile.TemporaryDirectory(prefix='fenjing-scan-check-') as tmp:
        manager = DramaManager(tmp)
        try:
            project = manager.register(str(directory))
            assert project['episodes'], 'Expected recognized episodes in the verification source'
            # Reproduce a previously saved scan from the old parser.
            legacy = dict(project, episodes=[], total_clips=0,
                          unmatched=[c['name'] for e in project['episodes'] for c in e['clips']])
            save_json(Path(tmp) / 'projects' / (project['id'] + '.json'), legacy)
            app = FastAPI()
            app.include_router(create_router(manager))
            app.mount('/static', StaticFiles(directory=BASE / 'app/web'), name='static')

            @app.get('/', response_class=HTMLResponse)
            def index():
                return (BASE / 'app/web/index.html').read_text(encoding='utf-8')

            @app.get('/api/media')
            def media():
                return {'files': []}

            with ExitStack() as stack:
                sock = stack.enter_context(socket.socket())
                sock.bind(('127.0.0.1', 0))
                url = f'http://127.0.0.1:{sock.getsockname()[1]}'
                server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
                thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
                thread.start()

                def stop_server():
                    server.should_exit = True
                    thread.join(timeout=10)

                stack.callback(stop_server)
                deadline = time.monotonic() + 10
                while not server.started:
                    if not thread.is_alive() or time.monotonic() > deadline:
                        raise RuntimeError('Isolated test server did not start')
                    time.sleep(.05)
                script = r'''
const fs = require('fs'), assert = require('node:assert/strict');
const { chromium } = require(process.env.FENJING_PLAYWRIGHT || 'playwright');
const [url, pid, directory, out, expectedText] = process.argv.slice(1);
const expected = JSON.parse(expectedText);
(async () => {
  const browser = await chromium.launch({channel:process.env.FENJING_BROWSER_CHANNEL, headless:true});
  try {
    const context = await browser.newContext({viewport:{width:1500,height:1000}});
    await context.addInitScript(({pid,directory}) => {
      if (!localStorage.getItem('fenjing.project')) {
        localStorage.setItem('fenjing.project',pid);
        localStorage.setItem('fenjing.directory',directory);
      }
    }, {pid,directory});
    const page = await context.newPage(), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url);
    async function checkView() {
      await page.waitForFunction(n => document.querySelectorAll('.episode-card').length === n, expected.episodes.length);
      await page.click('#episodesTab');
      await page.locator('#episodeDetails').evaluate(el => el.open = true);
      assert.equal(await page.locator('#projectSummary').innerText(), expected.episodes.length+' 集 · '+expected.total_clips+' 个镜头 · '+directory);
      assert.equal(await page.locator('#scanWarnings').isVisible(), false);
      assert.equal(await page.locator('#startBatch').count(), 0);
      for (let i=0;i<expected.episodes.length;i++) {
        const card = await page.locator('.episode-card').nth(i).innerText();
        assert.ok(card.includes('第 '+expected.episodes[i].episode+' 集'));
        assert.ok(card.includes(expected.episodes[i].shots.length+' 个镜头 · 可处理'));
      }
    }
    await checkView();
    const selected = '[data-episode="'+expected.episodes[0].episode+'"]';
    await page.locator(selected).check();
    await page.fill('#directory', directory);
    const scanned = page.waitForResponse(r => r.url().endsWith('/api/drama/projects') && r.request().method() === 'POST');
    await page.click('#scanBtn');
    const p = await (await scanned).json();
    assert.equal(p.total_clips,expected.total_clips);
    assert.deepEqual(p.episodes.map(e => ({episode:e.episode,shots:e.clips.map(c => c.shot)})),expected.episodes);
    assert.deepEqual(p.unmatched,[]);
    assert.ok(p.episodes.every(e => e.ready && e.conflicts.length === 0));
    await page.waitForFunction(id => localStorage.getItem('fenjing.project') === id, p.id);
    await checkView();
    assert.equal(await page.locator(selected).isChecked(), true);
    await page.reload();
    await checkView();
    assert.equal(await page.locator(selected).isChecked(), true);
    await page.waitForFunction(() => document.querySelector('#newPreviewStatus').textContent.startsWith('精确预览'), null, {timeout:30000});
    await page.screenshot({path:out+'/scan-desktop.png',fullPage:true});
    await page.locator('#episodeList').screenshot({path:out+'/episodes.png'});
    assert.deepEqual(errors,[]);
    fs.writeFileSync(out+'/browser-result.json',JSON.stringify({ok:true,directory,...expected,errors,checks:['restore legacy empty scan','scan button','numeric order','no conflicts','page reload'],service:'isolated temporary data and port'},null,2));
    console.log('BROWSER_SCAN_OK', expected.total_clips, 'clips');
  } finally { await browser.close(); }
})().catch(e => {console.error(e);process.exitCode=1;});
'''
                expected = {'total_clips': project['total_clips'], 'episodes': [
                    {'episode': e['episode'], 'shots': [c['shot'] for c in e['clips']]}
                    for e in project['episodes']]}
                subprocess.run([node_binary(), '-e', script, url, project['id'],
                                str(directory), str(out), json.dumps(expected)], check=True, timeout=90)
                _, dispatch = build_drama_tools(manager, project['id'], {})
                result = json.loads(dispatch['scan_episodes']({}))
                assert result['total_clips'] == expected['total_clips']
                assert all(e['ready'] and not e['conflicts'] for e in result['episodes'])
                assert not manager.list(), 'Scan verification must not create render jobs'
                save_json(out / 'tool-scan.json', result)
        finally:
            manager.close()
    assert before == [fingerprint(p) for p in sorted(directory.iterdir()) if p.is_file()]
    print('SOURCE_METADATA_UNCHANGED; NO_RENDER_JOBS_CREATED')


if __name__ == '__main__':
    main()
