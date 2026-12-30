// Shows an alert on the phone, also when no page is open. The message itself is empty (push.py): this asks the receiver what it is
// about. Without an answer, as when the phone is not at home, it is the record.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("push", e => e.waitUntil((async () => {
  let test = false, minutes = 0;  // null when the receiver no longer says that one is spinning: the alert came late
  try {
    const stop = new AbortController(); setTimeout(() => stop.abort(), 2500);
    const r = await fetch("/page/alert", { signal: stop.signal });
    if (r.ok) ({ test, minutes } = await r.json());
  } catch (e) {}
  const [title, body] = test ? ["Alerts are on", "You'll hear from GrooveSignal when a record is left spinning."]
    : minutes === null ? ["A record was left spinning", "This alert came late. The record may have stopped by now."]
    : ["Your record is still spinning", `The music ended ${minutes ? `over ${minutes} minutes` : "a while"} ago. Time to lift the needle.`];
  await self.registration.showNotification(title, { body, icon: "/icon-192.png", badge: "/icon-mono.png", tag: test ? "test" : "record" });
})()));
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window" }).then(([open]) => open ? open.focus() : self.clients.openWindow("/watch")));
});
