export const LANGUAGE_KEY = "tvd.ui-language";
export const LANGUAGE_OPTIONS = Object.freeze(["system", "zh-CN", "en", "ja"]);

const STRINGS = Object.freeze({
  app: ["TG 视频下载器", "TG Video Downloader", "TG 動画ダウンローダー"],
  brand: ["视频下载器", "Video Downloader", "動画ダウンローダー"],
  active: ["下载中", "Downloads", "ダウンロード中"],
  tasks: ["任务库", "Task library", "タスク一覧"],
  new: ["新建下载", "New download", "新規ダウンロード"],
  settings: ["设置", "Settings", "設定"],
  login: ["登录", "Sign in", "ログイン"],
  editor: ["编辑任务", "Edit task", "タスクを編集"],
  account: ["账号与登录", "Account and sign-in", "アカウントとログイン"],
  telegramAccount: ["Telegram 账号", "Telegram account", "Telegram アカウント"],
  signedOut: ["未登录", "Not signed in", "未ログイン"],
  logout: ["退出登录", "Sign out", "ログアウト"],
  recent: ["最近任务", "Recent tasks", "最近のタスク"],
  openNav: ["打开导航菜单", "Open navigation menu", "ナビゲーションメニューを開く"],
  expandNav: ["展开导航", "Expand navigation", "ナビゲーションを展開"],
  collapseNav: ["收起导航", "Collapse navigation", "ナビゲーションを折りたたむ"],
  closeNav: ["关闭导航", "Close navigation", "ナビゲーションを閉じる"],
  mainNav: ["主导航", "Main navigation", "メインナビゲーション"],
  downloadNav: ["下载导航", "Download navigation", "ダウンロードのナビゲーション"],
  shortNav: ["快捷操作", "Quick actions", "クイック操作"],
  bottomNav: ["底部导航", "Bottom navigation", "下部ナビゲーション"],
  settingsSubtitle: ["外观、下载目录与数据", "Appearance, download folder, and data", "外観、保存先、データ"],
  language: ["界面语言", "Interface language", "表示言語"],
  system: ["跟随系统", "Use system language", "システムの言語を使用"],
  languageNote: ["仅更改此浏览器或客户端的界面，不修改服务器设置。", "Changes the interface in this browser or app only. Server settings are unchanged.", "このブラウザーまたはアプリの表示言語のみ変更します。サーバー設定は変わりません。"],
  languageApply: ["刷新页面以全部应用", "Reload the page to apply everywhere", "ページを再読み込みしてすべてに適用"],
  languageApplyNote: ["导航已更新。其它页面可能仍显示旧语言，刷新后会全部更新。刷新前请先保存未提交的编辑。", "Navigation was updated. Reload to update any open pages still showing the previous language. Save any unsaved edits before reloading.", "ナビゲーションの言語を更新しました。以前の言語が残っているページには再読み込み後に反映されます。未保存の編集は先に保存してください。"],
});

const COLUMN = Object.freeze({ "zh-CN": 0, en: 1, ja: 2 });
let sessionPreference = null;
const subscribers = new Set();
const autonyms = Object.freeze({ "zh-CN": "简体中文", en: "English", ja: "日本語" });

export function languagePreference(storage) {
  if (sessionPreference !== null) return sessionPreference;
  try {
    const saved = (storage ?? globalThis.localStorage)?.getItem(LANGUAGE_KEY);
    return LANGUAGE_OPTIONS.includes(saved) ? saved : "system";
  } catch (_) {
    return "system";
  }
}

export function resolveLanguage(preference, languages = []) {
  if (Object.hasOwn(COLUMN, preference)) return preference;
  for (const language of languages) {
    const base = String(language).toLowerCase().split(/[-_]/, 1)[0];
    if (base === "zh") return "zh-CN";
    if (base === "en" || base === "ja") return base;
  }
  return "zh-CN";
}

export function activeLanguage() {
  const navigator = globalThis.window?.navigator;
  return resolveLanguage(languagePreference(), navigator?.languages ?? [navigator?.language]);
}

// Translate application-owned text only; keep user values in the surrounding expression.
export function tr(zh, en, ja, language = activeLanguage()) {
  return language === "en" ? en : language === "ja" ? ja : zh;
}

export function t(key, language = activeLanguage()) {
  if (!Object.hasOwn(STRINGS, key)) throw new Error("Unknown locale key: " + key);
  return STRINGS[key][COLUMN[language] ?? 0];
}

export function setLanguage(preference, storage) {
  if (!LANGUAGE_OPTIONS.includes(preference)) return false;
  sessionPreference = preference;
  try {
    (storage ?? globalThis.localStorage)?.setItem(LANGUAGE_KEY, preference);
  } catch (_) {
    // A blocked storage policy must not prevent switching the current page.
  }
  for (const subscriber of subscribers) subscriber();
  return true;
}

export function subscribeLanguage(callback) {
  subscribers.add(callback);
  return () => subscribers.delete(callback);
}

export function applyTranslations(root, language = activeLanguage()) {
  for (const [dataAttr, attribute] of [
    ["data-i18n", null], ["data-i18n-aria", "aria-label"], ["data-i18n-title", "title"],
  ]) {
    for (const node of root.querySelectorAll("[" + dataAttr + "]")) {
      const translated = t(node.getAttribute(dataAttr), language);
      if (attribute) node.setAttribute(attribute, translated);
      else node.textContent = translated;
    }
  }
}

export function languageOptions(language = activeLanguage()) {
  return LANGUAGE_OPTIONS.map(value => ({
    value,
    label: value === "system" ? t("system", language) : autonyms[value],
  }));
}
