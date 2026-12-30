// Signing in and out, on the timeline, the albums page and the settings: the end of the menu in the top, and the box that asks
// for the password. Looking may need no password, so a page asks only when something does.
"use strict";
let access = { password: false, signed_in: false };  // what the receiver last said
function problem(text) { $("problem").textContent = text || ""; $("problem").hidden = !text; }

$("menu").insertAdjacentHTML("beforeend", `<button id="in" hidden><svg class="ico" viewBox="0 0 100 100" aria-hidden="true"><path d="M66 7A46 46 0 1 0 66 93" fill="url(#tint) #192b41" stroke="#60a5fa" stroke-width="8"/><path class="go in" d="M90 50H52M66 35 51 50 66 65" stroke="#dbeafe" stroke-width="10"/></svg>Sign in</button>
  <button id="out" hidden><svg class="ico" viewBox="0 0 100 100" aria-hidden="true"><path d="M66 7A46 46 0 1 0 66 93" fill="url(#tint) #192b41" stroke="#60a5fa" stroke-width="8"/><path class="go" d="M42 50H78M64 35 79 50 64 65" stroke="#dbeafe" stroke-width="10"/></svg>Sign out</button>`);
document.querySelector("main").insertAdjacentHTML("afterend", `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><radialGradient id="tint" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#28456a"/><stop offset=".6" stop-color="#192b41"/><stop offset="1" stop-color="#0d1723"/></radialGradient></svg>
<dialog id="sign" aria-labelledby="sign-title">
  <form id="form">
    <h2 id="sign-title">Sign in</h2>
    <div id="ask"><p id="why"></p>
      <input id="password" type="password" autocomplete="current-password" aria-label="Password" required>
      <p class="note" id="wrong" role="alert" hidden></p>
      <details><summary>Forgot the password?</summary><p>Look for <b>GROOVESIGNAL_PASSWORD</b> in the receiver's .env file, if you have one. Otherwise set a new one with this command on the receiver:</p>
        <code id="reset"></code><p id="denied">On Linux, if it says "permission denied", put <b>sudo</b> before docker.</p></details></div>
    <div id="setup" hidden><p>No password is set yet.</p>
      <div id="docker" hidden><p>Run this on the receiver:</p>
        <code>docker exec -it groovesignal python -m backend.control password</code><p>On Linux, if it says "permission denied", put <b>sudo</b> before docker.</p></div>
      <div id="native" hidden><p>Run this in GrooveSignal's folder on the receiver:</p>
        <code>sudo python3 -m backend.control password</code></div></div>
    <div class="acts"><button class="go" id="enter">Sign in</button><button type="button" id="cancel">Cancel</button></div>
  </form>
</dialog>`);

// signing({ signed, left, open }) returns signIn(why, then), which asks for the password and then goes on with what
// was asked. What a page does: signed() once someone signed in, before then(); left() after signing out; open(box) to show
// the box.
function signing({ signed, left = () => location.reload(), open = box => { if (!box.open) box.showModal(); } }) {
  let after = null;
  async function signIn(why, then) {
    after = then;
    try { access = await call("GET", "/page/login"); }
    catch (e) { return problem("Can't reach the receiver. Try again."); }
    if (access.first) return location.assign("/welcome");
    $("why").textContent = why;
    $("ask").hidden = $("enter").hidden = !access.password;
    $("setup").hidden = access.password;
    $("docker").hidden = !access.docker;
    $("native").hidden = !!access.docker;
    $("reset").textContent = document.querySelector(access.docker ? "#docker code" : "#native code").textContent;
    $("denied").hidden = !access.docker;
    $("wrong").hidden = true;
    $("password").value = "";
    open($("sign"));
    if (access.password) $("password").focus();
  }
  $("form").onsubmit = async e => {
    e.preventDefault();
    if (!access.password) return;
    $("enter").disabled = true;
    try {
      await call("POST", "/page/login", { password: $("password").value });
      access.signed_in = true;
      $("sign").close();
      await signed();
      if (after) after();
    } catch (error) {
      $("wrong").textContent = error.status === 401 ? "Wrong password." : error.status === 429 ?
        "Too many tries. Wait a minute." : `Couldn't sign in: ${error.message}`;
      $("wrong").hidden = false;
      $("password").select();
    }
    $("enter").disabled = false;
  };
  $("cancel").onclick = () => $("sign").close();
  $("out").onclick = async () => { try { await call("DELETE", "/page/login"); left(); } catch (e) { problem("Couldn't sign out."); } };
  return signIn;
}

// The menu in the top.
function rest(show) { $("menu").hidden = !show; $("rest").setAttribute("aria-expanded", show); }
$("rest").onclick = () => rest($("menu").hidden);
document.addEventListener("click", e => { if (!e.target.closest("#rest")) rest(false); });
document.addEventListener("keydown", e => {
  if (e.key !== "Escape" || $("menu").hidden) return;
  if ($("menu").contains(document.activeElement)) $("rest").focus();
  rest(false);
});
