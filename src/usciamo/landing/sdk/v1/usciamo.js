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
//
// The invite's song is played here too, in the element a template marks with
// data-usciamo-song: see "The invite's song" below.
(function () {
  "use strict";

  const token = location.hash.slice(1);
  const api = /^[A-Za-z0-9_-]+$/.test(token) ? "/i/" + token : null;

  let loading = null;
  let mode = null;
  let dodges = 0;
  let sending = Promise.resolve();
  // What the page's policy blocked so far, and what else an author should
  // know; shown on the page in dev mode.
  const blocked = [];
  const notes = [];
  let problemsBox = null;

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
      if (code === "not_yours") {
        // Another device holds this invite. The link answers with the app's
        // own notice: the page goes there, and the template is told nothing.
        location.replace(api);
        return new Promise(() => {});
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
  // A creator's preview also gets a way out, `back` being the invite's page
  // in the panel: opened from the app on a Home Screen, the page has no
  // browser around it to close or to go back with.
  let modePill = null;

  function showModePill(text, back) {
    modePill = overlay({
      left: "50%",
      bottom: "calc(12px + env(safe-area-inset-bottom, 0px))",
      transform: "translateX(-50%)",
      display: "flex",
      alignItems: "center",
      gap: "10px",
      maxWidth: "calc(100vw - 16px)",
      boxSizing: "border-box",
      padding: back ? "5px 5px 5px 14px" : "6px 14px",
      borderRadius: "999px",
      background: "rgba(61, 35, 53, 0.92)",
      whiteSpace: "nowrap",
    });
    const label = document.createElement("span");
    label.textContent = text;
    label.setAttribute("role", "status");
    Object.assign(label.style, { minWidth: "0", overflow: "hidden", textOverflow: "ellipsis" });
    modePill.append(label);
    if (!back) return;
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "Chiudi";
    Object.assign(close.style, {
      flex: "none",
      minHeight: "36px",
      padding: "0 14px",
      border: "0",
      borderRadius: "999px",
      background: "#ffffff",
      color: "#3d2335",
      font: "inherit",
      fontWeight: "700",
      cursor: "pointer",
      // The label lets taps through to the page under it; the button takes its own.
      pointerEvents: "auto",
    });
    close.addEventListener("click", () => {
      // Once: a second tap would be a second step back.
      close.disabled = true;
      leavePreview(back);
    });
    // Until the page is come back to, kept alive by the browser as it was.
    addEventListener("pageshow", (event) => {
      if (event.persisted) close.disabled = false;
    });
    modePill.append(close);
  }

  // Back to where the creator came from: the panel opens a preview in the
  // window it is in, so that is a step back. With no page before this one
  // (the link opened by hand in a tab of its own) the way out is the invite's
  // page in the panel. Never by closing the window: in the app on a Home
  // Screen that closes the app.
  function leavePreview(back) {
    const fallBack = () => location.assign(back);
    const canGoBack = window.navigation && typeof navigation.canGoBack === "boolean"
      ? navigation.canGoBack
      : history.length > 1;
    if (!canGoBack) {
      fallBack();
      return;
    }
    // A step that stays on this page (a template with history of its own) is
    // not a way out.
    addEventListener("popstate", fallBack, { once: true });
    history.back();
    // Long enough for the page before to arrive on a slow connection.
    const timer = setTimeout(fallBack, 2500);
    // A browser may keep this page alive to come back to: nothing is left to
    // fire then.
    addEventListener("pagehide", () => {
      clearTimeout(timer);
      removeEventListener("popstate", fallBack);
    }, { once: true });
  }

  // The panel's address of the invite, as the server gives it to its creator:
  // a path of this site, or nothing.
  function panelPath(value) {
    return typeof value === "string" && /^\/[^/\\]/.test(value) ? value : null;
  }

  // In dev mode, what the policy refused is put in front of the author: on a
  // recipient's phone the same thing would simply not work, with no notice.
  function showProblems() {
    if (mode !== "dev" || blocked.length + notes.length === 0) return;
    if (!problemsBox) {
      problemsBox = overlay({ top: "0", left: "0", right: "0", padding: "10px 14px", background: "#b91c1c" });
      problemsBox.setAttribute("role", "alert");
    }
    const lines = blocked.length ? ["Bloccato dalla policy della pagina: " + blocked.join("; ")] : [];
    problemsBox.textContent = lines.concat(notes).join(" · ");
  }

  function note(text) {
    if (!notes.includes(text)) notes.push(text);
    showProblems();
  }

  document.addEventListener("securitypolicyviolation", (event) => {
    blocked.push(`${event.blockedURI || "inline"} (${event.effectiveDirective})`);
    showProblems();
  });

  // --- The invite's song ---
  //
  // Played here and not by templates: one place for what browsers make fragile
  // (nothing may sound before a tap) and for what Apple asks of whoever plays
  // its previews (title, artist, a link to the song, the attribution). A
  // template gives the player a place, an element with data-usciamo-song, and
  // a look: the classes below and data-state (waiting, playing, paused) on the
  // element are what its CSS hangs on.

  const SONG_BUTTON = {
    waiting: "Senza musica",
    playing: "Ferma la musica",
    paused: "Fai partire la musica",
  };
  let song = null;

  function part(tag, className, text) {
    const el = document.createElement(tag);
    el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  function whenParsed(run) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", run, { once: true });
    } else {
      run();
    }
  }

  function setSongState(state) {
    if (!song) return;
    song.state = state;
    song.slot.dataset.state = state;
    song.toggle.textContent = SONG_BUTTON[state];
  }

  // A clip that cannot be played takes its player away: no broken control.
  function dropSong() {
    if (!song) return;
    song.slot.replaceChildren();
    song.slot.hidden = true;
    delete song.slot.dataset.state;
    song = null;
  }

  function startSong() {
    // No sound without a visible way to stop it. A template may bring the
    // player up with the tap that leaves its opening: the song then starts
    // once its handler has run (see setUpSong). Only a player still out of
    // sight when that tap is over (its click comes a moment after its
    // pointerup) is worth telling an author.
    if (song.slot.getClientRects().length === 0) {
      setTimeout(() => {
        if (song && song.state === "waiting" && song.slot.getClientRects().length === 0) {
          note("La canzone non parte: l'elemento data-usciamo-song non è visibile");
        }
      }, 400);
      return;
    }
    if (!song.audio) {
      // Created at the first tap: until then the browser has not contacted
      // the host of the clip.
      const audio = new Audio();
      audio.loop = true;
      audio.preload = "none";
      audio.addEventListener("playing", () => setSongState("playing"));
      audio.addEventListener("pause", () => setSongState("paused"));
      audio.addEventListener("error", dropSong);
      audio.src = song.source.preview_url;
      song.audio = audio;
    }
    // Refused when the browser sees no tap behind the call: the state stays as
    // it is and the next tap tries again. One tap may get here twice (pointerup,
    // then click), which is harmless and covers browsers that honour only one.
    song.audio.play().catch(() => {});
  }

  // While it waits, the first tap anywhere on the page starts the song. Taps,
  // not keys: Enter and Space on a button arrive as clicks, and a Tab on the
  // way to "Senza musica" must not start what it is going to decline.
  function onFirstTap(event) {
    if (!song || song.state !== "waiting") return;
    // The player's own controls say what they do, and so does the SDK's label.
    if (song.slot.contains(event.target)) return;
    if (modePill && modePill.contains(event.target)) return;
    startSong();
  }

  function onSongButton() {
    if (!song) return;
    if (song.state === "playing") {
      song.resume = false;
      song.audio.pause();
    } else if (song.state === "waiting") {
      // Declined before it ever sounded.
      setSongState("paused");
    } else {
      startSong();
    }
  }

  // A phone keeps playing a page it no longer shows: stop, and pick up again
  // on return if the browser lets us without a new tap.
  function onSongVisibility() {
    if (!song || !song.audio) return;
    if (document.visibilityState === "hidden") {
      song.resume = song.state === "playing";
      if (song.resume) song.audio.pause();
    } else if (song.resume) {
      song.resume = false;
      song.audio.play().catch(() => {});
    }
  }

  function setUpSong(info, source) {
    const slot = document.querySelector("[data-usciamo-song]");
    if (!slot) return;
    const usable = info && source && /^https:\/\//.test(source.preview_url) && /^https:\/\//.test(source.store_url);
    if (!usable) {
      slot.hidden = true;
      return;
    }
    const toggle = part("button", "usciamo-song-toggle");
    toggle.type = "button";
    const link = part("a", "usciamo-song-link", "Ascolta su Apple Music");
    link.href = source.store_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    slot.replaceChildren(
      toggle,
      part("span", "usciamo-song-title", info.title),
      part("span", "usciamo-song-artist", info.artist),
      link,
      part("span", "usciamo-song-credit", "provided courtesy of iTunes"),
    );
    song = { slot, toggle, source, audio: null, state: null, resume: false };
    setSongState("waiting");
    slot.hidden = false;
    toggle.addEventListener("click", onSongButton);
    // pointerup as well, for a page that cancels the click of some tap.
    document.addEventListener("click", onFirstTap, true);
    document.addEventListener("pointerup", onFirstTap, true);
    // And the click once more on its way out, after the template's own
    // handlers: a tap that brought the player into view starts the song too,
    // still inside the tap, which is where a browser lets sound begin.
    document.addEventListener("click", onFirstTap);
    document.addEventListener("visibilitychange", onSongVisibility);
  }

  // The invite data. Safe to call more than once: the request is made once.
  function ready() {
    if (!loading) {
      loading = call("GET", "/data").then((data) => {
        mode = data.mode;
        // The owner's own visit reports nothing; the dev server wants it all.
        if (mode !== "preview") onceShown(() => reportSeen(0));
        if (mode === "preview") showModePill("Anteprima: non registra nulla", panelPath(data.panel));
        if (mode === "dev") showModePill("Sviluppo: dati di esempio");
        showProblems();
        whenParsed(() => setUpSong(data.invite.song, data.player));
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
