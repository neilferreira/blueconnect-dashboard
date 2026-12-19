"use strict";

// Sign-in with Amazon Cognito, for a page that has no server of its own: the OAuth 2.0
// authorization code flow with PKCE. The password and the authenticator code are typed into
// Cognito's pages, never into this one. What comes back is a short-lived access token, which
// the API checks on every request, and a refresh token that keeps this browser signed in.
//
// config.js sets window.BLUECONNECT_AUTH = { domain: "https://...", clientId: "..." }.
// Without it (the local dev server) nothing here is used and the API is called as it is.

window.blueconnectAuth = (() => {
  const config = window.BLUECONNECT_AUTH || null;
  const SESSION = "blueconnect.session";   // the tokens, kept so a return visit is still signed in
  const PENDING = "blueconnect.signin";    // one sign-in attempt, between leaving and coming back
  const PENDING_MS = 20 * 60000;
  const EARLY_MS = 60000;                  // renew an access token this long before it expires
  let renewing = null;

  const redirectUri = () => window.location.origin + "/";

  function base64url(bytes) {
    let text = "";
    for (const byte of bytes) text += String.fromCharCode(byte);
    return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  const random = (length) => base64url(crypto.getRandomValues(new Uint8Array(length)));

  function session() {
    try {
      const value = JSON.parse(localStorage.getItem(SESSION));
      return value && value.access && value.expires ? value : null;
    } catch (error) {
      return null;
    }
  }

  function save(tokens, previous) {
    localStorage.setItem(SESSION, JSON.stringify({
      access: tokens.access_token,
      refresh: tokens.refresh_token || (previous && previous.refresh) || null,
      expires: Date.now() + Number(tokens.expires_in) * 1000,
    }));
  }

  const forget = () => localStorage.removeItem(SESSION);

  function post(path, fields) {
    return fetch(config.domain + path, {
      method: "POST",
      body: new URLSearchParams({ client_id: config.clientId, ...fields }),
      cache: "no-store",
    });
  }

  // Leaves this page for Cognito's sign-in page.
  async function signIn() {
    const verifier = random(48);
    const state = random(16);
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
    localStorage.setItem(PENDING, JSON.stringify({ verifier, state, started: Date.now() }));
    const query = new URLSearchParams({
      response_type: "code",
      client_id: config.clientId,
      redirect_uri: redirectUri(),
      scope: "openid",
      state,
      code_challenge: base64url(new Uint8Array(digest)),
      code_challenge_method: "S256",
    });
    window.location.assign(config.domain + "/oauth2/authorize?" + query);
  }

  function takePending() {
    try {
      const pending = JSON.parse(localStorage.getItem(PENDING));
      localStorage.removeItem(PENDING);
      return pending && Date.now() - pending.started < PENDING_MS ? pending : null;
    } catch (error) {
      return null;
    }
  }

  // Call once when the page loads. If Cognito has just sent the browser back with a one-time
  // code, this swaps it for tokens. Resolves to { signedIn, problem }.
  async function start() {
    if (!config) return { signedIn: true };
    const query = new URLSearchParams(window.location.search);
    if (!query.has("code") && !query.has("error")) return { signedIn: Boolean(session()) };

    const pending = takePending();
    window.history.replaceState(null, "", window.location.pathname);  // the code is no use twice
    const failed = (problem) => ({ signedIn: Boolean(session()), problem });
    if (query.has("error")) return failed("Sign-in was not completed.");
    if (!pending || pending.state !== query.get("state")) {
      return failed("That sign-in was not started from this browser. Please try again.");
    }
    try {
      const response = await post("/oauth2/token", {
        grant_type: "authorization_code",
        code: query.get("code"),
        redirect_uri: redirectUri(),
        code_verifier: pending.verifier,
      });
      if (!response.ok) return failed("Sign-in could not be completed. Please try again.");
      save(await response.json(), null);
      return { signedIn: true };
    } catch (error) {
      return failed("The sign-in service could not be reached. Please try again.");
    }
  }

  async function renew(current) {
    const response = await post("/oauth2/token", { grant_type: "refresh_token", refresh_token: current.refresh });
    if (response.status === 400 || response.status === 401) {
      // Refresh tokens are single-use. Another tab may have just used this one: take what it stored.
      const latest = session();
      if (latest && latest.refresh !== current.refresh && latest.expires - Date.now() > EARLY_MS) return latest.access;
      forget();  // otherwise the sign-in has run out or been revoked
      return null;
    }
    // Anything else (busy, unreachable) says nothing about the sign-in: keep it and try again later.
    if (!response.ok) throw new Error("HTTP " + response.status);
    save(await response.json(), current);
    return session().access;
  }

  // A current access token, or null when the person has to sign in again. force renews it even
  // if it looks current, for when the API has just refused it.
  function token(force) {
    const current = session();
    if (!current) return Promise.resolve(null);
    if (!force && current.expires - Date.now() > EARLY_MS) return Promise.resolve(current.access);
    if (!current.refresh) {
      forget();
      return Promise.resolve(null);
    }
    if (!renewing) renewing = renew(current).finally(() => { renewing = null; });
    return renewing;
  }

  // Ends the sign-in everywhere this refresh token was good, then at Cognito's own pages.
  async function signOut() {
    const current = session();
    forget();
    if (current && current.refresh) {
      try {
        await post("/oauth2/revoke", { token: current.refresh });
      } catch (error) {
        // signed out in this browser regardless
      }
    }
    const query = new URLSearchParams({ client_id: config.clientId, logout_uri: redirectUri() });
    window.location.assign(config.domain + "/logout?" + query);
  }

  return { enabled: Boolean(config), start, token, signIn, signOut };
})();
