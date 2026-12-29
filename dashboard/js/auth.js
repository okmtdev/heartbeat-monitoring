// Cognito のログイン画面を使う（認可コード + PKCE）。パスワードがこの画面を通ることはない。
const STORE = "heartbeat.session";
const PENDING = "heartbeat.login";

const base64url = (bytes) => btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
const random = () => base64url(crypto.getRandomValues(new Uint8Array(32)));
const home = () => `${location.origin}/`;

export function createAuth(settings) {
  if (!settings) return { token: async () => null, enabled: false };

  let session = JSON.parse(localStorage.getItem(STORE) ?? "null");
  let refreshing = null;

  const save = (tokens) => {
    session = {
      access: tokens.access_token,
      refresh: tokens.refresh_token ?? session?.refresh,
      expires: Date.now() + tokens.expires_in * 1000,
    };
    localStorage.setItem(STORE, JSON.stringify(session));
  };

  const exchange = async (fields) => {
    const response = await fetch(`${settings.domain}/oauth2/token`, {
      method: "POST",
      body: new URLSearchParams({ client_id: settings.client_id, ...fields }),
    });
    // 4xx はログインが無効になったとき。それ以外の失敗では、ログイン状態を捨てずに再試行させる。
    if (response.status >= 400 && response.status < 500) return false;
    if (!response.ok) throw new Error("ログインの更新に失敗しました");
    save(await response.json());
    return true;
  };

  const login = async () => {
    const verifier = random();
    const state = random();
    sessionStorage.setItem(PENDING, JSON.stringify({ verifier, state }));
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    const query = new URLSearchParams({
      response_type: "code",
      client_id: settings.client_id,
      redirect_uri: home(),
      scope: "openid email",
      state,
      code_challenge: base64url(new Uint8Array(digest)),
      code_challenge_method: "S256",
    });
    location.assign(`${settings.domain}/oauth2/authorize?${query}`);
    return new Promise(() => {}); // 画面が移るまで、この先の処理を進めない
  };

  const refresh = async () => {
    if (session?.refresh && (await exchange({ grant_type: "refresh_token", refresh_token: session.refresh }))) return;
    localStorage.removeItem(STORE);
    session = null;
    await login();
  };

  return {
    enabled: true,
    /** ログイン画面から戻ってきたところなら、ログインを完了させる。 */
    async start() {
      const query = new URLSearchParams(location.search);
      const pending = JSON.parse(sessionStorage.getItem(PENDING) ?? "null");
      sessionStorage.removeItem(PENDING);
      if (query.has("code") || query.has("error")) history.replaceState(null, "", "/");
      if (query.has("code") && pending && query.get("state") === pending.state) {
        await exchange({ grant_type: "authorization_code", code: query.get("code"), redirect_uri: home(), code_verifier: pending.verifier });
      } else if (query.has("error")) {
        throw new Error(`ログインできませんでした（${query.get("error_description") ?? query.get("error")}）`);
      }
    },
    async token({ force = false } = {}) {
      if (!session || force || session.expires < Date.now() + 60_000) {
        refreshing ??= refresh().finally(() => (refreshing = null));
        await refreshing;
      }
      return session.access;
    },
    logout() {
      localStorage.removeItem(STORE);
      const query = new URLSearchParams({ client_id: settings.client_id, logout_uri: home() });
      location.assign(`${settings.domain}/logout?${query}`);
    },
  };
}
