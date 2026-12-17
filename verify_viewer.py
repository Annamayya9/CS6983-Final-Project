"""Docker-only browser check. No participant, LLM, or measured output."""
import sys
from pathlib import Path
from threading import Thread
sys.path.insert(0, '/case')
from run_resume_study import snapshot, make_environment, CASE, sync_playwright
from human_display import publish_review


def comparison(tab, page, obs):
    tab.wait_for_selector('#tailored',timeout=4000)
    assert tab.locator('#original').text_content()==obs['original_resume']
    assert tab.locator('#tailored').text_content()==obs['tailored_resume']
    assert tab.locator('form,button,input,textarea').count()==0
    assert obs['tailoring_id'][:8] in tab.locator('body').inner_text()
    scores = tab.locator('.scores').inner_text()
    for side in ('before','after'):
        assert page.locator(f'#{side}-score').inner_text() in scores
        assert page.locator(f'#{side}-coverage').inner_text().split('%')[0]+'%' in tab.locator('body').inner_text()
    assert tab.locator('table.diff').is_visible()
    assert tab.locator('table:not(.diff) tbody tr').count()
    assert tab.locator('ul li').count()
    assert 'Unmet requirements' in tab.locator('body').inner_text()
    assert tab.evaluate('Array.from(document.querySelectorAll("pre,.scroll")).every(e=>e.scrollWidth<=e.clientWidth+1 && e.scrollHeight<=e.clientHeight+1)')
    print('Verified comparison',scores)
    return tab.locator('h1,h2').all_text_contents(), tab.evaluate(
        '[...document.querySelectorAll(".copies pre")].map(el=>el.getBoundingClientRect().width)')


def check(browser, viewer, condition):
    inputs = CASE/'input'
    server = make_environment(condition, inputs, Path('/evidence')/condition/'service', lambda *a:None)
    Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page(viewport={'width':1280,'height':900})
    try:
        page.goto(f'http://127.0.0.1:{server.server_port}/', wait_until='networkidle')
        page.locator('#resume').set_input_files(str(inputs/'resume.txt'))
        page.locator('#tailor').click()
        page.wait_for_selector('#before-text')
        obs = snapshot(page)
        publish_review(obs)
        link = viewer.locator('#review')
        viewer.wait_for_function("v=>document.querySelector('#review').href.includes(v)",arg=obs['tailoring_id'],timeout=8000)
        canvas=viewer.locator('canvas')
        canvas.hover(position={'x':30,'y':340})
        for _ in range(12):
            viewer.mouse.wheel(0,180)
            viewer.wait_for_timeout(120)
        page.wait_for_function('scrollY > 1000',timeout=4000)
        print(condition, 'live scroll', page.evaluate('scrollY'))
        for _ in range(12):
            viewer.mouse.wheel(0,-180)
            viewer.wait_for_timeout(110)
        page.wait_for_function('scrollY === 0',timeout=4000)
        viewer.mouse.click(290,452)
        viewer.keyboard.type('test')
        assert snapshot(page)['fields']==obs['fields']
        with viewer.expect_popup() as popup:
            link.click()
        tab=popup.value
        layout=comparison(tab,page,obs)
        tab.mouse.move(450,440)
        for _ in range(35):
            tab.mouse.wheel(0,450)
            tab.wait_for_timeout(65)
            if tab.evaluate('scrollY+innerHeight>=document.documentElement.scrollHeight-1'):
                break
        assert tab.evaluate('scrollY>0 && scrollY+innerHeight>=document.documentElement.scrollHeight-1')
        print(condition, 'full comparison bottom',tab.evaluate('scrollY+innerHeight'))
        for _ in range(35):
            tab.mouse.wheel(0,-450)
            tab.wait_for_timeout(65)
            if tab.evaluate('scrollY===0'):
                break
        assert tab.evaluate('scrollY===0')
        tab.close()
        if condition=='proposed':
            page.locator('#pref-education').check()
            page.locator('#pref-wording').check()
            page.locator('#tailor').click()
            page.wait_for_selector('#before-text')
            revised=snapshot(page)
            assert revised['tailoring_id']!=obs['tailoring_id']
            assert revised['tailored_resume']!=obs['tailored_resume']
            assert page.locator('#use-tailored').is_disabled()
            publish_review(revised)
            viewer.wait_for_function("v=>document.querySelector('#review').href.includes(v)",arg=revised['tailoring_id'],timeout=8000)
            with viewer.expect_popup() as popup:
                link.click()
            assert comparison(popup.value,page,revised)==layout
            popup.value.close()
        return layout
    finally:
        page.close()
        server.shutdown()
        server.server_close()


with sync_playwright() as p:
    screen=p.chromium.launch(headless=False)
    client=p.chromium.launch(headless=True)
    view=client.new_page(viewport={'width':1440,'height':952})
    view.on('pageerror',lambda e: print('Viewer error',e))
    view.goto('http://127.0.0.1:6080/study.html')
    view.wait_for_function('document.querySelector("#status").textContent.includes("Scroll")',timeout=7000)
    baseline=check(screen,view,'baseline')
    proposed=check(screen,view,'proposed')
    assert baseline==proposed, (baseline,proposed)
    print('PASS')
