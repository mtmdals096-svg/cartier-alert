import json
import os
import sys
import requests
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
IS_MANUAL_RUN = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"

if not BOT_TOKEN or not CHAT_ID:
    print("오류: BOT_TOKEN 또는 CHAT_ID Secret이 비어 있습니다.")
    sys.exit(1)

PRODUCT_NAME = "까르띠에 다무르 브레이슬릿 SM (화이트 골드 / CRB6037200)"
PRODUCT_URL = (
    "https://www.cartier.com/ko-kr/%EC%A3%BC%EC%96%BC%EB%A6%AC/"
    "%EB%B8%8C%EB%A0%88%EC%9D%B4%EC%8A%AC%EB%A6%BF/"
    "%EB%8B%A4%EC%9D%B4%EC%95%84%EB%AA%AC%EB%93%9C-%EC%BB%AC%EB%A0%89%EC%85%98/"
    "%EA%B9%8C%EB%A5%B4%EB%9D%A0%EC%97%90-%EB%8B%A4%EB%AC%B4%EB%A5%B4-"
    "%EB%B8%8C%EB%A0%88%EC%9D%B4%EC%8A%AC%EB%A6%BF-%EB%B8%8C%EB%A6%B4%EB%A6%AC%EC%96%B8%ED%8A%B8-"
    "%EC%BB%B7-%EB%8B%A4%EC%9D%B4%EC%95%84%EB%AA%AC%EB%93%9C-%EC%8A%A4%EB%AA%B0%28small%29-"
    "%EB%AA%A8%EB%8D%B8-CRB6037200.html"
)


def send_telegram(message: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    res = requests.post(
        url,
        json={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": False},
        timeout=15,
    )
    res.raise_for_status()


def check_stock() -> tuple[bool | None, str]:
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            viewport={"width": 1440, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        try:
            response = page.goto(PRODUCT_URL, wait_until="domcontentloaded", timeout=35000)
            if not response or response.status >= 400:
                status = response.status if response else "No Response"
                return None, f"접속 실패 (HTTP {status})"

            # 동적 UI 로딩 대기
            page.wait_for_timeout(5000)

            # 국가 선택 팝업이 뜰 경우 닫기
            stay_btn = page.get_by_text("현재 사이트로 계속하기")
            if stay_btn.count() > 0 and stay_btn.first.is_visible():
                stay_btn.first.click()
                page.wait_for_timeout(1000)

            # 1) 화면에 실제로 보이는 '쇼핑백에 추가하기' 버튼 확인
            add_to_bag = page.locator("button:has-text('쇼핑백에 추가하기')")
            add_visible = any(
                add_to_bag.nth(i).is_visible() and add_to_bag.nth(i).is_enabled()
                for i in range(add_to_bag.count())
            )

            # 2) 화면에 실제로 보이는 품절 문구 확인
            sold_out_visible = False
            for txt in ["현재 온라인 구매 불가", "재입고알림 신청하기"]:
                loc = page.get_by_text(txt)
                if any(loc.nth(i).is_visible() for i in range(loc.count())):
                    sold_out_visible = True
                    break

            # 3) 페이지 구조화 데이터(JSON-LD) 보조 확인
            ld_in_stock = None
            scripts = page.locator("script[type='application/ld+json']")
            for i in range(scripts.count()):
                try:
                    data = json.loads(scripts.nth(i).inner_text())
                    items = data if isinstance(data, list) else [data]
                    for item in items:
                        offers = item.get("offers")
                        if isinstance(offers, dict):
                            avail = str(offers.get("availability", ""))
                            if "InStock" in avail:
                                ld_in_stock = True
                            elif "OutOfStock" in avail:
                                ld_in_stock = False
                except Exception:
                    continue

            if add_visible and not sold_out_visible:
                return True, "쇼핑백에 추가하기 버튼 활성화됨"
            if sold_out_visible:
                return False, "현재 온라인 구매 불가 / 재입고알림 표시됨"
            if ld_in_stock is True:
                return True, "구조화 데이터(InStock) 감지"

            return False, "구매 버튼 미노출 (품절 상태)"
        except Exception as e:
            return None, f"페이지 확인 오류: {e}"
        finally:
            browser.close()


def main() -> None:
    in_stock, detail = check_stock()
    print(f"[검사 결과] in_stock={in_stock} | {detail}")

    if in_stock is True:
        send_telegram(
            f"🚨 [까르띠에 재입고 감지!]\n\n"
            f"제품: {PRODUCT_NAME}\n"
            f"상태: {detail}\n"
            f"바로 구매하기: {PRODUCT_URL}"
        )
    elif IS_MANUAL_RUN:
        if in_stock is False:
            status_msg = "정상 작동 중 (현재는 품절 상태)"
        else:
            status_msg = "접속 차단 또는 오류 발생"
        send_telegram(
            f"🧪 [테스트 실행 완료]\n\n"
            f"결과: {status_msg}\n"
            f"상세: {detail}"
        )


if __name__ == "__main__":
    main()
