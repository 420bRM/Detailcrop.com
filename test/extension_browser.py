"""실제 Chromium에 확장을 로드해 전달·재시도·중복 방지를 확인합니다.

python -m pip install playwright
python -m playwright install chromium
python test/extension_browser.py
"""
import base64
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / 'extension' / 'build'
SHOTS = ROOT / 'extension' / 'store' / 'screenshots-1.1-final'
SHOTS.mkdir(exist_ok=True)

def wait(page, expression):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(100)
    raise AssertionError(expression)

def picture(color, name):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><rect width="800" height="600" fill="{color}"/><circle cx="400" cy="300" r="160" fill="#e8b45a"/><text x="400" y="320" text-anchor="middle" font-size="48">{name}</text></svg>'
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode()).decode()

with sync_playwright() as p:
    for lang in ['ko', 'en', 'ja']:
        with TemporaryDirectory(prefix='detailcrop-test-', ignore_cleanup_errors=True) as profile:
            context = p.chromium.launch_persistent_context(profile, channel='chromium', headless=True,
                locale=lang, viewport={'width': 360, 'height': 800},
                args=[f'--disable-extensions-except={EXT}', f'--load-extension={EXT}', f'--lang={lang}'])
            errors = []
            context.add_init_script(f'if (globalThis.chrome?.i18n) chrome.i18n.getUILanguage = () => {json.dumps(lang)};')
            external = []
            context.on('page', lambda page: page.on('pageerror', lambda error: errors.append(str(error))))
            context.on('request', lambda request: external.append(request.url) if request.url.startswith(('http:', 'https:')) else None)
            worker = context.service_workers[0] if context.service_workers else context.wait_for_event('serviceworker')
            origin = '/'.join(worker.url.split('/')[:3])
            panel = context.new_page()
            panel.goto(origin + '/panel.html')
            wait(panel, '!!window.__dcPanel')
            assert panel.locator('html').get_attribute('lang') == lang
            panel.screenshot(path=str(SHOTS / f'{lang}-1-empty.png'))
            src = picture('#214457', 'DetailCrop')
            panel.evaluate('(src) => __dcPanel.add(src, "")', src)
            wait(panel, '__dcPanel.items()[0]?.s === "ready"')
            assert panel.get_by_role('button', name={'ko':'삭제','en':'Remove','ja':'削除'}[lang], exact=True).count() == 1
            panel.screenshot(path=str(SHOTS / f'{lang}-2-gathered.png'))
            # 빠른 중복 클릭도 한 묶음만 추가해야 합니다.
            panel.evaluate('document.querySelector("#goBtn").click(); document.querySelector("#goBtn").click()')
            wait(panel, '__dcPanel.items()[0]?.sent === true')
            tool = next(page for page in context.pages if '/tool.html' in page.url)
            assert tool.evaluate('S.items.filter(i => !i.isSample).length') == 1
            panel.screenshot(path=str(SHOTS / f'{lang}-3-sent.png'))
            panel.reload()
            wait(panel, '__dcPanel.items()[0]?.sent === true')
            assert panel.locator('#goBtn').is_disabled()
            # 열린 도구에 새 그림만 추가합니다.
            panel.evaluate('(src) => __dcPanel.add(src, "")', picture('#44634b', 'Second'))
            wait(panel, '__dcPanel.items().length === 2 && __dcPanel.items()[1].s === "ready"')
            panel.locator('#goBtn').click()
            wait(panel, '__dcPanel.items()[1]?.sent === true')
            assert tool.evaluate('S.items.filter(i => !i.isSample).length') == 2
            # 이미지 MIME만 있고 해독할 수 없는 자료를 성공으로 표시하지 않습니다.
            panel.evaluate('__dcPanel.add("data:image/png;base64,YmFk", "")')
            wait(panel, '__dcPanel.items()[2]?.s === "ready"')
            panel.locator('#goBtn').click()
            wait(panel, '!document.querySelector("#goBtn").disabled')
            assert not panel.evaluate('!!__dcPanel.items()[2].sent')
            assert tool.evaluate('S.items.filter(i => !i.isSample).length') == 2
            assert panel.locator('#note').is_visible()
            panel.screenshot(path=str(SHOTS / f'{lang}-4-retry.png'))
            tool.locator('.extNote button').click()
            tool.set_viewport_size({'width': 1280, 'height': 800})
            tool.evaluate('(lang) => { S.lang = lang; render(); }', lang)
            tool.evaluate('window.scrollTo(0, document.querySelector("#work").offsetTop)')
            tool.screenshot(path=str(SHOTS / f'{lang}-store.png'))
            # 생성된 ZIP이 비어 있지 않은지도 확인합니다.
            with tool.expect_download() as download:
                tool.locator('#exportAll').click()
            archive = download.value
            assert archive.failure() is None
            assert Path(archive.path()).stat().st_size > 100
            # 백그라운드 전달 실패 뒤에도 버튼을 복구하고 성공으로 표시하지 않습니다.
            panel.evaluate('''() => {
              const send = chrome.runtime.sendMessage.bind(chrome.runtime);
              chrome.runtime.sendMessage = msg => msg.type === 'dc-batch'
                ? Promise.reject(new Error('test disconnect')) : send(msg);
            }''')
            panel.locator('#goBtn').click()
            wait(panel, '!document.querySelector("#goBtn").disabled')
            assert not panel.evaluate('!!__dcPanel.items()[2].sent')
            assert not errors, errors
            assert not external, external
            print(json.dumps({'lang':lang, 'items':2, 'duplicate':False, 'restored_sent':True, 'invalid_rejected':True, 'disconnect_recovered':True, 'zip':True}))
            context.close()
