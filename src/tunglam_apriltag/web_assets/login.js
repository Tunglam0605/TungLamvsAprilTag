const messages = {
  vi: {
    description: "Đăng nhập để quản lý hệ thống giám sát kho đa camera.",
    token: "Mã truy cập",
    signIn: "Đăng nhập",
    signingIn: "Đang đăng nhập…",
    loginFailed: "Đăng nhập thất bại.",
    switchLanguage: "Switch to English",
  },
  en: {
    description: "Sign in to manage the multi-camera warehouse monitoring system.",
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
    location.replace("/");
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
