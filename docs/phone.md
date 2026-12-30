# On your phone or tablet

You can put GrooveSignal on your Home Screen and open it like an app. You don't need an app store. It works at home, on the same Wi-Fi as GrooveSignal.

You need GrooveSignal's address. The welcome page showed it at the end of the setup. To see it again, open `http://localhost:8080/welcome` on the Mac or PC that runs GrooveSignal. If you've set up HTTPS, use that address instead.

Choose yours: [iPhone](#iphone), [iPad](#ipad) or [Pixel and other Android](#pixel-and-other-android).

## Do you need HTTPS?

No, you can start without it. Your address then looks like `http://192.168.1.20:8080`.

[HTTPS](https.md) is a free extra that takes around 15 minutes to set up. Your address is then a name, such as `https://your-choice.duckdns.org`. This is what it adds:

| | Without HTTPS | With HTTPS |
|---|---|---|
| On an iPhone or iPad | Full screen, like an app | The same |
| On Android | Opens in Chrome, with the address on top | Full screen, like an app |
| [Song and cover on the lock screen](using.md#on-your-phones-lock-screen) | Yes | Yes |
| [Alert when a record is left spinning](#alerts-when-a-record-is-left-spinning) | With a second app, ntfy | From GrooveSignal itself |

If you add HTTPS later, remove GrooveSignal from your Home Screen and add it again from the new address.

## iPhone

1. Open Safari and type your address, including the `http://` or `https://` in front.

   - **With HTTPS,** it may ask for GrooveSignal's password. If it doesn't, just go on.
   - **Without HTTPS,** Safari may say that the page isn't secure. That's normal for an address at home, and you can go on.

2. Tap the button to the left of the address, then **Share**.

   <img width="520" src="images/phone-iphone-share.webp" alt="Safari on an iPhone: the button to the left of the address, and Share in its menu">

   If you already see the Share button, a square with an arrow, tap that. On iOS 26, tap ⋯ to the right of the address first.

3. Scroll down and tap **Add to Home Screen**. If it isn't there, tap **View More**, or **Edit Actions** at the bottom of the list.
4. Leave **Open as Web App** on and tap **Add**.

   <img width="520" src="images/phone-iphone-add.webp" alt="Add to Home Screen in the list, then Open as Web App turned on, and Add at the top">

5. Open GrooveSignal from your Home Screen. To change things there, [sign in](#sign-in), even if you already did in Safari.

## iPad

1. Open Safari and type your address, as [on an iPhone](#iphone).
2. Tap the Share button at the top, a square with an arrow.
3. Tap **Add to Home Screen**. If it isn't there, tap **View More** first.
4. Leave **Open as Web App** on and tap **Add**.

   <img width="520" src="images/phone-ipad.webp" alt="Safari on an iPad: the Share button at the top right, and Add to Home Screen in its list">

5. Open GrooveSignal from your Home Screen. To change things there, [sign in](#sign-in), even if you already did in Safari.

To use the iPad as a display next to your record player, don't use the icon. Open your address in Safari with `/watch?awake` at the end. [That keeps the screen on](using.md#on-a-tv-or-tablet).

## Pixel and other Android

1. Open Chrome and type your address, including the `http://` or `https://` in front. With HTTPS, it may ask for GrooveSignal's password.

   If the page doesn't open, Chrome may not be [allowed to reach your home network](#android-the-page-doesnt-open).

2. Tap ⋮ at the top right, then **Install and create shortcut**. Older versions call it **Add to Home screen**.
3. Now it depends on your address:

   - **With HTTPS,** tap **Install**, then **Install** again.
   - **Without HTTPS,** tap **Create shortcut**, then **Add**. If your phone asks once more, confirm it.

   <img width="520" src="images/phone-android-install.webp" alt="Chrome on Android: Install and create shortcut in the menu, then Install or Create shortcut">

4. Open GrooveSignal from your Home screen.

   <img width="520" src="images/phone-android-compare.webp" alt="Without HTTPS, Chrome's address bar stays on top. With HTTPS, Now playing fills the screen">

These steps are for Chrome. In Samsung's browser, look for **Add page to**, then **Home screen**.

## Sign in

Anyone at home can look without signing in. To change something or turn on alerts, sign in once on each device:

1. Tap the screen on Now playing, then tap the **Timeline** icon at the top.
2. Tap ⋯, then **Sign in**, and enter GrooveSignal's password.

   <img width="520" src="images/phone-sign-in.webp" alt="The icons at the top of Now playing, and Sign in in the menu of Timeline">

**Settings** now shows at the top too.

## Alerts when a record is left spinning

Your phone can tell you when the music is over but the record still turns. [More about this](using.md#a-record-left-spinning)

### With HTTPS

On an iPhone or iPad, you need iOS 16.4 or later. Do this on each phone:

1. Open GrooveSignal from your Home Screen.
2. [Sign in](#sign-in) and open **Settings**.
3. Under **Record left spinning**, tap **Alert this phone**. On a tablet, it says **Alert this tablet**. When your phone asks about notifications, tap **Allow**.

   <img width="520" src="images/phone-alerts.webp" alt="Alert this phone in GrooveSignal's settings, and the question whether to allow notifications">

4. Tap **Test** and lock your phone. An alert should arrive.

### Without HTTPS

This uses [ntfy](https://ntfy.sh), a free app.

1. Install ntfy on your phone.
2. [Sign in](#sign-in) to GrooveSignal and open **Settings**. Under **Record left spinning**, open **Without HTTPS: use the ntfy app** and turn on **Send to ntfy**. It shows a topic, which is the name your alerts are sent to.
3. In ntfy, tap + and enter that topic. Keep it to yourself, because anyone who knows it can read the alerts.
4. Back in Settings, tap **Test**. An alert should arrive.

## If something doesn't work

### Android: the page doesn't open

Since Android 17, Chrome needs your permission to reach devices at home, and that includes GrooveSignal.

1. Open your phone's Settings, then **Apps**, **Chrome** and **Permissions**. If you don't see Chrome, tap **See all apps**.
2. Tap **Nearby devices** and choose **Allow**.
3. Close Chrome completely and open it again.

   <img width="520" src="images/phone-android-nearby.webp" alt="Android's settings for Chrome: Permissions, then Nearby devices, set to Allow">

If it already says Allow, turn it off and on again. If you use another browser, do the same for that one.

### Everything else

| What you see | What to do |
|---|---|
| The page doesn't open on any phone | Check that the phone is on your home Wi-Fi, not on mobile data, a guest network or a VPN. Then see [Problems](problems.md#the-page-doesnt-open) |
| Only the `https://` address doesn't open | See [If it doesn't work](https.md#if-it-doesnt-work) in the HTTPS guide |
| Android still shows the address on top | It was added as a shortcut. Remove it, open the `https://` address in Chrome and choose **Install** |
| There's no button to alert this phone or tablet | Check that **Record left spinning** is on, and open GrooveSignal at its `https://` address. On an iPhone or iPad, use the icon on the Home Screen. If you added it before you had HTTPS, remove it and add it again |
| Alerts are blocked | **iPhone:** open Settings, then **Notifications** and **GrooveSignal**. **Android:** hold the GrooveSignal icon, then tap **App info** and **Notifications** |

## Remove it

- **iPhone or iPad:** hold the icon, then choose **Delete Bookmark**.
- **Android:** hold the icon and drag it to **Uninstall**. For a shortcut, it's **Remove**.

If the phone gets alerts, stop them too. With HTTPS, remove the phone from the list in GrooveSignal's Settings, under **Record left spinning**. With ntfy, remove the topic in the ntfy app.
