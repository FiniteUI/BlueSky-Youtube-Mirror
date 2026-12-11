from playwright.sync_api import sync_playwright

DEFAULT_TIMEOUT = 30000

# content to wait for when loading the page
WAIT_FOR_CONTENT_SELECTOR = 'ytd-backstage-post-thread-renderer #attachment, ytd-backstage-post-thread-renderer #content-text'
SCREENSHOT_CONTENT_SELECTOR = 'ytd-backstage-post-thread-renderer'


def get_community_post_screenshot(url, timeout=None):
    screenshot = None

    print(f'Generating screenshot from url [{url}]...')

    try:
        with sync_playwright() as pw:
            print('Loading Chromium browser...')
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_viewport_size({'width': 1024, 'height': 1366})

            print(f'Loading url [{url}]...')
            page.goto(url, wait_until='domcontentloaded', timeout=timeout)

            if not timeout:
                timeout = DEFAULT_TIMEOUT
            page.locator(WAIT_FOR_CONTENT_SELECTOR).first.wait_for(state='visible', timeout=timeout)

            # small wait for youtube to finish displaying items
            page.wait_for_timeout(1500)

            print('Taking screenshot...')
            post = page.locator(SCREENSHOT_CONTENT_SELECTOR).first
            screenshot = post.screenshot()
            #screenshot = BytesIO(screenshot)

            print('Unloading browser...')
            browser.close()
    except Exception as e:
        print('Failed to generate screenshot...')
        print(e)

    return screenshot
