import time
from DrissionPage import ChromiumPage


# Lower-cased substrings that strongly indicate we're still on a Cloudflare
# challenge / interstitial page. Kept broad on purpose so localisation and
# future wording tweaks still match.
_CF_TITLE_MARKERS = (
    "just a moment",          # en (classic)
    "checking your browser",  # en (older IUAM)
    "verifying you are human",  # en (Turnstile interstitial)
    "please wait",            # en (generic)
    "un moment",              # fr
    "warten sie",             # de
    "esperando",              # es
    "un momento",             # es
    "attendere",              # it
    "\u7a0d\u5019",           # zh "稍候"
    "\u9a57\u8b49",           # zh-TW "驗證"
    "\u9a8c\u8bc1",           # zh-CN "验证"
)

# DOM hints that the Turnstile / challenge widget is on the page. Used as a
# secondary signal in addition to the title.
_CF_DOM_HINTS = (
    'input[name="cf-turnstile-response"]',
    'input[name="cf_captcha_kind"]',
    "#challenge-form",
    "#challenge-running",
    "#challenge-stage",
    "iframe[src*='challenges.cloudflare.com']",
)


class CloudflareBypasser:
    def __init__(self, driver: ChromiumPage, max_retries=-1, log=True):
        self.driver = driver
        self.max_retries = max_retries
        self.log = log

    # ------------------------------------------------------------------ utils

    def log_message(self, message):
        if self.log:
            print(message)

    @staticmethod
    def _safe_children(ele):
        """children() can raise on detached / stale nodes; normalise to []."""
        try:
            return ele.children() or []
        except Exception:
            return []

    @staticmethod
    def _safe_shadow_root(ele):
        try:
            return ele.shadow_root
        except Exception:
            return None

    # -------------------------------------------------------- shadow DOM walk

    def search_recursively_shadow_root_with_iframe(self, ele):
        shadow = self._safe_shadow_root(ele)
        if shadow:
            try:
                first = shadow.child()
                if first is not None and getattr(first, "tag", None) == "iframe":
                    return first
            except Exception:
                pass
            # Fall through: keep walking, the iframe might be nested deeper.
        for child in self._safe_children(ele):
            result = self.search_recursively_shadow_root_with_iframe(child)
            if result:
                return result
        return None

    def search_recursively_shadow_root_with_cf_input(self, ele):
        shadow = self._safe_shadow_root(ele)
        if shadow:
            try:
                found = shadow.ele("tag:input")
                if found:
                    return found
            except Exception:
                pass
        for child in self._safe_children(ele):
            result = self.search_recursively_shadow_root_with_cf_input(child)
            if result:
                return result
        return None

    # ------------------------------------------------------------- locate btn

    def _locate_cf_button_fast(self):
        """Fast path: use the hidden turnstile <input> as an anchor to reach
        the real clickable checkbox inside the widget's shadow DOM.

        Any step of that chain can blow up if the widget isn't on the page
        yet, or the DOM layout changes, so it's all wrapped defensively.
        """
        try:
            eles = self.driver.eles("tag:input") or []
        except Exception:
            return None

        for ele in eles:
            try:
                attrs = ele.attrs or {}
                if attrs.get("type") != "hidden":
                    continue
                if "turnstile" not in (attrs.get("name") or ""):
                    continue
                # parent -> shadow -> first child (iframe body wrapper)
                # -> body -> shadow -> input (the visible checkbox)
                return (
                    ele.parent()
                    .shadow_root.child()("tag:body")
                    .shadow_root("tag:input")
                )
            except Exception:
                continue
        return None

    def locate_cf_button(self):
        button = self._locate_cf_button_fast()
        if button:
            return button

        self.log_message("Basic search failed. Searching for button recursively.")
        try:
            body = self.driver.ele("tag:body")
        except Exception:
            body = None
        if body is None:
            self.log_message("Page body not available. Button search failed.")
            return None

        iframe = self.search_recursively_shadow_root_with_iframe(body)
        if not iframe:
            self.log_message("Iframe not found. Button search failed.")
            return None

        try:
            iframe_body = iframe("tag:body")
        except Exception:
            iframe_body = None
        if iframe_body is None:
            self.log_message("Iframe body not available. Button search failed.")
            return None

        return self.search_recursively_shadow_root_with_cf_input(iframe_body)

    # ----------------------------------------------------------------- click

    def click_verification_button(self):
        try:
            button = self.locate_cf_button()
            if button:
                self.log_message("Verification button found. Attempting to click.")
                button.click()
            else:
                self.log_message("Verification button not found.")
        except Exception as e:
            self.log_message(f"Error clicking verification button: {e}")

    # ------------------------------------------------------ challenge detect

    def _title_looks_like_challenge(self) -> bool:
        try:
            title = (self.driver.title or "").lower()
        except Exception:
            return False
        return any(marker in title for marker in _CF_TITLE_MARKERS)

    def _dom_looks_like_challenge(self) -> bool:
        for selector in _CF_DOM_HINTS:
            try:
                # timeout=0 so we don't block the polling loop on each check.
                hit = self.driver.ele(f"css:{selector}", timeout=0)
            except Exception:
                hit = None
            if hit:
                return True
        return False

    def is_bypassed(self) -> bool:
        """Return True when we believe the challenge page is gone.

        A page is considered bypassed only when neither the title nor the DOM
        still show challenge markers. Errors during detection are treated as
        "still on challenge" so the loop keeps retrying rather than exiting
        with a false positive.
        """
        try:
            if self._title_looks_like_challenge():
                return False
            if self._dom_looks_like_challenge():
                return False
            return True
        except Exception as e:
            self.log_message(f"Error checking bypass status: {e}")
            return False

    # ------------------------------------------------------------ main loop

    def bypass(self):
        try_count = 0

        while not self.is_bypassed():
            if 0 < self.max_retries + 1 <= try_count:
                self.log_message("Exceeded maximum retries. Bypass failed.")
                break

            self.log_message(
                f"Attempt {try_count + 1}: Verification page detected. Trying to bypass..."
            )
            self.click_verification_button()

            try_count += 1
            time.sleep(2)

        if self.is_bypassed():
            self.log_message("Bypass successful.")
        else:
            self.log_message("Bypass failed.")
