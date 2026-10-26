/**
 * Logic trang đăng nhập độc lập với SPA chính.
 * Giá trị `next` chỉ chấp nhận hash nội bộ trong allow-list để tránh chuyển
 * hướng người dùng sang URL ngoài sau khi xác thực.
 */
const messages = {
  vi: {
    description: "Dùng mã Vận hành hoặc Quản trị để mở đúng quyền được cấp.",
    token: "Mã truy cập",
    signIn: "Đăng nhập",
    signingIn: "Đang đăng nhập…",
    loginFailed: "Đăng nhập thất bại.",
    switchLanguage: "Switch to English",
  },
  en: {
    description: "Use an Operations or Administration code to open the assigned access level.",
    token: "Access token",
    signIn: "Sign in",
    signingIn: "Signing in…",
    loginFailed: "Sign-in failed.",
    switchLanguage: "Chuyển sang tiếng Việt",
  },
};

let language = localStorage.getItem("apriltag_lang") === "en" ? "en" : "vi";
const text = key => messages[language][key] || key;
const languageButton = document.getElementById("loginLanguage");
const form = document.getElementById("loginForm");
const token = document.getElementById("token");
const submit = document.getElementById("loginSubmit");
const error = document.getElementById("loginError");
const STATIC_RETURN_HASHES = new Set([
  "#/overview",
  "#/cameras",
  "#/warehouse",
  "#/warehouse-settings",
  "#/integration",
  "#/camera/new",
]);
const CAMERA_RETURN_HASH = /^#\/camera\/[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/;

export function safeReturnHash(value) {
  if (typeof value !== "string") return null;
  return STATIC_RETURN_HASHES.has(value) || CAMERA_RETURN_HASH.test(value) ? value : null;
}

function canonicalizeLoginLocation() {
  // Chuẩn hóa URL để hash đích chỉ xuất hiện trong tham số `next` duy nhất.
  const parameters = new URLSearchParams(location.search);
  const returnHash = safeReturnHash(parameters.get("next")) || safeReturnHash(location.hash);
  const canonicalUrl = returnHash
    ? `/login?next=${encodeURIComponent(returnHash)}`
    : "/login";
  if (`${location.pathname}${location.search}${location.hash}` !== canonicalUrl) {
    history.replaceState(null, "", canonicalUrl);
  }
  return returnHash;
}

const returnHash = canonicalizeLoginLocation();

function applyLanguage() {
  document.documentElement.lang = language;
  document.querySelectorAll("[data-i18n]").forEach(element => {
    element.textContent = text(element.dataset.i18n);
  });
  languageButton.textContent = language === "vi" ? "EN" : "VI";
  languageButton.setAttribute("aria-label", text("switchLanguage"));
}

languageButton.addEventListener("click", () => {
  language = language === "vi" ? "en" : "vi";
  localStorage.setItem("apriltag_lang", language);
  applyLanguage();
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  submit.disabled = true;
  submit.textContent = text("signingIn");
  error.textContent = "";
  try {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token: token.value}),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || text("loginFailed"));
    location.replace(returnHash ? `/${returnHash}` : "/#/warehouse");
  } catch (requestError) {
    error.textContent = requestError.message;
    token.value = "";
    token.focus();
  } finally {
    submit.disabled = false;
    submit.textContent = text("signIn");
  }
});

applyLanguage();

if (window.matchMedia("(pointer: fine)").matches) {
  requestAnimationFrame(() => token.focus({preventScroll: true}));
}

