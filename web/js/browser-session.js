export const serviceRoot = globalThis.location?.pathname?.startsWith("/app/TVD/") ? "/app/TVD" : "";
// Web administrator session and Telegram accounts are deliberately separate.
export function hasBrowserSession(status) {
  return status?.ok === true && status.auth_required === true &&
    status.authenticated === true && status.desktop === false;
}

export async function logoutBrowser({
  send = globalThis.fetch,
  redirect = (path) => globalThis.location.replace(path),
} = {}) {
  const response = await send(serviceRoot + "/auth/logout", {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  if (!response.ok || (await response.json())?.ok !== true) {
    throw new Error("退出此浏览器失败，请重试。");
  }
  const phone = globalThis.navigator?.userAgent?.includes(" TVDPhone/3.2");
  redirect(serviceRoot + (phone ? "/login#device-logout" : "/login"));
}
