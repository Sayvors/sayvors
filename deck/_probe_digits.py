from playwright.sync_api import sync_playwright
import json

with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    page = b.new_page()
    out = page.evaluate("""() => {
        const d = new Date('2026-12-25T10:00:00Z');
        return {
          arSA_num: new Intl.NumberFormat('ar-SA').format(1234),
          arSALatn_num: new Intl.NumberFormat('ar-SA-u-nu-latn').format(1234),
          ar_num: new Intl.NumberFormat('ar').format(1234),
          arSA_date: new Intl.DateTimeFormat('ar-SA').format(d),
          arSALatn_date: new Intl.DateTimeFormat('ar-SA-u-nu-latn').format(d),
          ar_date: new Intl.DateTimeFormat('ar').format(d),
          ar_tolocale: (1234).toLocaleString('ar'),
          arSA_tolocale: (1234).toLocaleString('ar-SA'),
        };
    }""")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    b.close()
