import os
import sys
import requests
from patchright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
IS_MANUAL_RUN = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"

if not BOT_TOKEN or not CHAT_ID:
    print("오류: BOT_TOKEN 또는 CHAT_ID Secret이 비어 있습니다.")
    sys.exit(1)

PRODUCT_NAME = "까르띠에 다무르 브레이슬릿 SM (화이트 골드 / CRB6037200)"
HOME_URL = "https://www.cartier.com/ko-kr"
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


def is_truly_visible(locator) -> bool:
    """DOM에 숨겨지거나 투명 처리된 가짜 버튼을 걸러내고 실제 화면에 보이는 요소만 True 반환"""
    try:
        if not locator.is_visible():
            return False
        box = locator.bounding_box()
        if not box or box["width"] <= 10 or box["height"] <= 10:
            return False
        return bool(
            locator.evaluate(
                """el => {
                    const s = window.getComputedStyle(el);
                    return s.display !== 'none'
                        && s.visibility !== 'hidden'
                        && parseFloat(s.opacity) > 0.1;
                }"""
            )
        )
    except Exception:
        return False


def check_stock() -> tuple[bool | None, str]:
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir="/tmp/cartier_profile",
            channel="chrome",
            headless=False,
            locale="ko-KR",
            timezone_id="Asia/Seoul",
            viewport={"width": 1440, "height": 900},
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            try:
                page.goto(HOME_URL, wait_until="domcontentloaded", timeout=25000)
                page.wait_for_timeout(3000)
            except Exception:
                pass

            response = page.goto(
                PRODUCT_URL,
                wait_until="domcontentloaded",
                timeout=35000,
                referer=HOME_URL,
            )
            if not response or response.status >= 400:
                status = response.status if response else "No Response"
                return None, f"접속 실패 (HTTP {status})"

            page.wait_for_timeout(5000)

            # 쿠키 동의 팝업 닫기
            cookie_btn = page.locator("#onetrust-accept-btn-handler")
            if cookie_btn.count() > 0 and cookie_btn.first.is_visible():
                cookie_btn.first.click()
                page.wait_for_timeout(1000)

            # 국가 변경 팝업 닫기
            stay_btn = page.get_by_text("현재 사이트로 계속하기")
            if stay_btn.count() > 0 and stay_btn.first.is_visible():
                stay_btn.first.click()
                page.wait_for_timeout(1500)

            # 상품 페이지 정상 로드 확인
            body_text = page.locator("body").inner_text()
            if "다무르" not in body_text and "B6037200" not in body_text:
                return None, f"상품 페이지 미로드 (현재 제목: {page.title()})"

            # 1) 품절 표시 요소 확인 ('상담원 연결' 최우선 체크)
            sold_out_keywords = [
                "상담원 연결",
                "현재 온라인 구매 불가",
                "재입고알림 신청하기",
                "재입고 알림 신청하기",
            ]
            visible_sold_out = []
            for kw in sold_out_keywords:
                loc = page.get_by_text(kw, exact=False)
                for i in range(loc.count()):
                    if is_truly_visible(loc.nth(i)):
                        visible_sold_out.append(kw)
                        break

            # 2) 실제 클릭 가능한 '쇼핑백에 추가하기' / '쇼핑백 담기' 버튼 확인
            buy_keywords = ["쇼핑백에 추가하기", "쇼핑백 담기"]
            visible_buy = []
            for kw in buy_keywords:
                btns = page.locator(f"button:has-text('{kw}'), a:has-text('{kw}')")
                for i in range(btns.count()):
                    btn = btns.nth(i)
                    if not is_truly_visible(btn) or not btn.is_enabled():
                        continue
                    cls = (btn.get_attribute("class") or "").lower()
                    aria_disabled = (btn.get_attribute("aria-disabled") or "").lower()
                    if (
                        aria_disabled != "true"
                        and "disabled" not in cls
                        and "hidden" not in cls
                        and "d-none" not in cls
                    ):
                        visible_buy.append(kw)
                        break

            # 최종 판정: '상담원 연결' 등 품절 표시가 없고, 쇼핑백 버튼이 실제로 보일 때만 재고 있음
            if visible_sold_out:
                return False, f"품절 상태 확인됨 (표시된 문구: {', '.join(visible_sold_out)})"

            if visible_buy:
                return True, f"구매 버튼 활성화됨 ({', '.join(visible_buy)})"

            return False, "구매 버튼 미노출 (품절 추정)"

        except Exception as e:
            return None, f"페이지 확인 오류: {e}"
        finally:
            context.close()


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
        status_msg = (
            "정상 작동 중 (현재는 품절 상태)"
            if in_stock is False
            else "접속 오류 또는 리다이렉트"
        )
        send_telegram(
            f"🧪 [테스트 실행 완료]\n\n"
            f"결과: {status_msg}\n"
            f"상세: {detail}"
        )


if __name__ == "__main__":
    main()
