// After an update of the receiver, open pages load themselves again: a phone keeps an app's old page for
// days, and nobody wants to reload a TV. The receiver says which pages it has; a page asks once a minute and when it is
// looked at again. It waits while someone is using it, and for as long as hold() says something would be lost. leave() is called
// just before.
// fresh(hold, leave)
const fresh = (hold, leave = () => {}) => {
  const REST = 60000;
  let mine = null, stale = false, used = 0;
  for (const kind of ["pointerdown", "keydown", "wheel", "touchmove", "input"]) addEventListener(kind, () => used = Date.now(), { capture: true, passive: true });
  async function look(back) {
    if (document.hidden) return;
    try {  // also when it is known to be stale: a page that reloads while the receiver is off is gone
      const { pages } = await (await fetch("/page/now")).json();
      if (!pages && !stale) return;  // not signed in where reading needs it
      mine = mine || pages; stale = stale || pages !== mine;
    } catch (e) { return; }  // restarting, perhaps
    const asks = document.querySelector("dialog[open]");  // one left at "sign in" loses nothing, but someone may be fetching the password
    if (stale && (back === true || Date.now() - used > REST) && !document.fullscreenElement && !(asks && (back === true || asks.id !== "sign")) && !hold()) { leave(); location.reload(); }
  }
  document.addEventListener("visibilitychange", () => look(true));
  setInterval(look, REST);
  look();
};
