import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
import requests
from patchright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
IS_MANUAL_RUN = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"

if not BOT_TOKEN or not CHAT_ID:
    print("오류: BOT_TOKEN 또는 CHAT_ID Secret이 비어 있습니다.", flush=True)
    sys.exit(1)

KST = timezone(timedelta(hours=9))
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

# 약 3분 간격 (봇 탐지 완화를 위해 170~190초 미세 랜덤 적용)
CHECK_MIN_SEC = 170
CHECK_MAX_SEC = 190
END_HOUR_KST = 17  # 오후 5시 정각 종료


def send_telegram(message: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    res = requests.post(
        url,
        json={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": False},
        timeout=15,
    )
    res.raise_for_status()


def is_truly_visible(locator) -> bool:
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


def dismiss_popups(page) -> None:
    try:
        cookie_btn = page.locator("#onetrust-accept-btn-handler")
        if cookie_btn.count() > 0 and cookie_btn.first.is_visible():
            cookie_btn.first.click()
            page.wait_for_timeout(800)
    except Exception:
        pass

    try:
        stay_btn = page.get_by_text("현재 사이트로 계속하기")
        if stay_btn.count() > 0 and stay_btn.first.is_visible():
            stay_btn.first.click()
            page.wait_for_timeout(1200)
    except Exception:
        pass


def inspect_page(page, is_first_load: bool) -> tuple[bool | None, str]:
    try:
        if is_first_load or "CRB6037200" not in page.url:
            response = page.goto(
                PRODUCT_URL,
                wait_until="domcontentloaded",
                timeout=35000,
                referer=HOME_URL,
            )
        else:
            response = page.reload(wait_until="domcontentloaded", timeout=35000)

        if not response or response.status >= 400:
            status = response.status if response else "No Response"
            return None, f"접속 실패 (HTTP {status})"

        page.wait_for_timeout(4500)
        dismiss_popups(page)

        body_text = page.locator("body").inner_text()
        if "다무르" not in body_text and "B6037200" not in body_text:
            return None, f"상품 페이지 미로드 (제목: {page.title()})"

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

        if visible_sold_out:
            return False, f"품절 상태 ({', '.join(visible_sold_out)})"
        if visible_buy:
            return True, f"구매 버튼 활성화됨 ({', '.join(visible_buy)})"

        return False, "구매 버튼 미노출 (품절 추정)"
    except Exception as e:
        return None, f"페이지 확인 오류: {e}"


def main() -> None:
    start_time = time.time()
    now_kst = datetime.now(KST)

    # 자동 스케줄이 오후 5시 이후로 지연 시작된 경우 즉시 종료 (수동 테스트는 시간 무관 실행)
    if not IS_MANUAL_RUN and now_kst.hour >= END_HOUR_KST:
        print(f"[{now_kst.strftime('%H:%M:%S')} KST] 오후 5시 이후이므로 종료합니다.", flush=True)
        return

    alerted = False
    consecutive_errors = 0
    attempt = 0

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

            while True:
                attempt += 1
                now_kst = datetime.now(KST)
                now_str = now_kst.strftime("%H:%M:%S")
                in_stock, detail = inspect_page(page, is_first_load=(attempt == 1))
                print(f"[{now_str} KST] #{attempt} in_stock={in_stock} | {detail}", flush=True)

                if in_stock is True:
                    consecutive_errors = 0
                    if not alerted:
                        send_telegram(
                            f"🚨 [까르띠에 재입고 감지!]\n\n"
                            f"제품: {PRODUCT_NAME}\n"
                            f"상태: {detail}\n"
                            f"확인 시각: {now_str}\n"
                            f"바로 구매하기: {PRODUCT_URL}"
                        )
                        alerted = True
                elif in_stock is False:
                    consecutive_errors = 0
                    alerted = False
                else:
                    consecutive_errors += 1

                # 수동 테스트(Run workflow)는 시간대와 상관없이 1회만 확인 후 결과 전송
                if IS_MANUAL_RUN:
                    if in_stock is not True:
                        status_msg = (
                            "정상 작동 중 (현재 품절)"
                            if in_stock is False
                            else "접속 오류 또는 차단"
                        )
                        send_telegram(
                            f"🧪 [수동 테스트 완료]\n\n"
                            f"결과: {status_msg}\n"
                            f"상세: {detail}\n"
                            f"시각: {now_str} KST"
                        )
                    break

                if consecutive_errors >= 3:
                    print("연속 3회 접속 오류로 이번 시간대 세션을 종료합니다.", flush=True)
                    break

                elapsed = time.time() - start_time
                now_kst = datetime.now(KST)

                # 오후 5시 정각이 넘으면 종료
                if now_kst.hour >= END_HOUR_KST:
                    print("오후 5시 감시 종료 시각 도달.", flush=True)
                    break

                # 오후 4시 이전 세션은 57분 경과 시 종료해 다음 정각(:55) 세션에 넘김
                if now_kst.hour < 16 and elapsed >= 57 * 60:
                    print("1시간 감시 완료. 다음 시간대 세션으로 넘깁니다.", flush=True)
                    break

                # 안전장치: 단일 실행 최대 70분 제한
                if elapsed >= 70 * 60:
                    break

                wait_sec = random.uniform(CHECK_MIN_SEC, CHECK_MAX_SEC)
                next_kst = datetime.now(KST) + timedelta(seconds=wait_sec)
                if next_kst.hour >= END_HOUR_KST:
                    print("다음 확인 시각이 오후 5시 이후이므로 종료합니다.", flush=True)
                    break
                time.sleep(wait_sec)
        finally:
            context.close()


if __name__ == "__main__":
    main()
