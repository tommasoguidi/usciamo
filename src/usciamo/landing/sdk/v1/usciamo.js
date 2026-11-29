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
// (the template dev server: sample data, reports printed in its terminal).
(function () {
  "use strict";

  const token = location.hash.slice(1);
  const api = /^[A-Za-z0-9_-]+$/.test(token) ? "/i/" + token : null;

  let loading = null;
  let mode = null;
  let dodges = 0;
  let sending = Promise.resolve();
  // What the page's policy blocked so far; shown on the page in dev mode.
  const blocked = [];
  let blockedBox = null;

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

  // Runs once the page is actually on screen: two frames after now, and not
  // while the tab is hidden (animation frames do not fire there).
  function onceShown(run) {
    if (document.visibilityState === "visible") {
      requestAnimationFrame(() => requestAnimationFrame(run));
      return;
    }
    document.addEventListener("visibilitychange", function wait() {
      if (document.visibilityState !== "visible") return;
      document.removeEventListener("visibilitychange", wait);
      onceShown(run);
    });
  }

  // Tells the server the invite was opened. Only this marks an invite "seen":
  // fetching the link does not. A few retries, since phones drop connections.
  function reportSeen(attempt) {
    call("POST", "/seen").catch((error) => {
      if (error.code === "network" && attempt < 3) {
        setTimeout(() => reportSeen(attempt + 1), 1000 * 2 ** attempt);
      }
    });
  }

  function overlay(styles) {
    const box = document.createElement("div");
    Object.assign(box.style, {
      position: "fixed",
      zIndex: "2147483647",
      color: "#ffffff",
      font: "600 13px/1.3 system-ui, sans-serif",
      pointerEvents: "none",
      ...styles,
    });
    document.body.append(box);
    return box;
  }

  // Outside live mode, say so on the page: what happens here is not recorded.
  function showModePill(text) {
    const pill = overlay({
      left: "50%",
      bottom: "12px",
      transform: "translateX(-50%)",
      padding: "6px 14px",
      borderRadius: "999px",
      background: "rgba(61, 35, 53, 0.92)",
      whiteSpace: "nowrap",
    });
    pill.textContent = text;
    pill.setAttribute("role", "status");
  }

  // In dev mode, what the policy refused is put in front of the author: on a
  // recipient's phone the same thing would simply not work, with no notice.
  function showBlocked() {
    if (mode !== "dev" || blocked.length === 0) return;
    if (!blockedBox) {
      blockedBox = overlay({ top: "0", left: "0", right: "0", padding: "10px 14px", background: "#b91c1c" });
      blockedBox.setAttribute("role", "alert");
    }
    blockedBox.textContent = "Bloccato dalla policy della pagina: " + blocked.join("; ");
  }

  document.addEventListener("securitypolicyviolation", (event) => {
    blocked.push(`${event.blockedURI || "inline"} (${event.effectiveDirective})`);
    showBlocked();
  });

  // The invite data. Safe to call more than once: the request is made once.
  function ready() {
    if (!loading) {
      loading = call("GET", "/data").then((data) => {
        mode = data.mode;
        // The owner's own visit reports nothing; the dev server wants it all.
        if (mode !== "preview") onceShown(() => reportSeen(0));
        if (mode === "preview") showModePill("Anteprima: non viene registrato nulla");
        if (mode === "dev") showModePill("Sviluppo: dati di esempio");
        showBlocked();
        return data.invite;
      });
    }
    return loading;
  }

  // Counts a dodge. Fire and forget: a lost count must never break the page.
  function track(event) {
    if (event !== "no_attempt") return;
    dodges += 1;
    if (mode !== "preview") call("POST", "/dodge", { count: dodges }).catch(() => {});
  }

  // Sends the answer; rejects with an Error whose .code says why. In preview
  // the server checks it and stores nothing. Answers go one at a time, so a
  // double tap cannot land them out of order.
  function answer(payload) {
    const sent = sending.then(() => call("POST", "/answer", payload));
    sending = sent.catch(() => {});
    return sent.then(() => undefined);
  }

  window.usciamo = { ready, track, answer };
})();
