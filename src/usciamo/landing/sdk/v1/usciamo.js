// usciamo SDK, version 1: a template's only channel to the app.
//
//   const invite = await usciamo.ready();   // the invite data
//   usciamo.track("no_attempt");            // one more dodge of the No
//   await usciamo.answer({ ... });          // the answer
//
// The contract is in templates/README.md. The invite's token travels in the
// URL fragment of the template's document; every call goes to /i/<token>/...
// on the same origin, and the server says in which mode to run: "live",
// "preview" (the invite's owner looking at it: nothing is recorded) or "dev"
// (the template dev server).
(function () {
  "use strict";

  const token = location.hash.slice(1);
  const api = /^[A-Za-z0-9_-]+$/.test(token) ? "/i/" + token : null;

  let loading = null;
  let mode = null;
  let dodges = 0;

  function failure(code, status) {
    const error = new Error("usciamo: " + code);
    error.code = code;
    error.status = status || 0;
    return error;
  }

  async function call(method, path, body) {
    if (!api) throw failure("no_invite");
    let response;
    try {
      response = await fetch(api + path, {
        method,
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
        // Lets a request outlive the page, for answers sent just before leaving.
        keepalive: method === "POST",
      });
    } catch {
      throw failure("network");
    }
    if (!response.ok) {
      let code = "error";
      try {
        code = (await response.json()).error || code;
      } catch {
        // Not our JSON (a proxy's error page): keep the generic code.
      }
      throw failure(code, response.status);
    }
    return response.status === 204 ? null : response.json();
  }

  // The invite data. Safe to call more than once: the request is made once.
  function ready() {
    if (!loading) {
      loading = call("GET", "/data").then((data) => {
        mode = data.mode;
        return data.invite;
      });
    }
    return loading;
  }

  // Counts a dodge. Fire and forget: a lost count must never break the page.
  function track(event) {
    if (event !== "no_attempt") return;
    dodges += 1;
    if (mode === "live") call("POST", "/dodge", { count: dodges }).catch(() => {});
  }

  // Sends the answer; rejects with an Error whose .code says why.
  function answer(payload) {
    return call("POST", "/answer", payload).then(() => undefined);
  }

  window.usciamo = { ready, track, answer };
})();
