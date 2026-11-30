// js/profile.js
// Protected profile page (web_src/profile.html): route guard, username, verify-email banner.

import { auth, getProfile, friendlyError } from "./firebase.js";
import { onAuthStateChanged, sendEmailVerification } from "https://www.gstatic.com/firebasejs/12.19.0/firebase-auth.js";

const resendBtn = document.getElementById("resend-btn");

// Route guard: runs once Firebase knows who is signed in, and again on logout (so logging
// out from the nav on this page also redirects to login). Hiding the page is just for looks;
// the real protection is firestore.rules, which only let the owner read users/{uid}.
onAuthStateChanged(auth, async (user) => {
    if (!user) return (window.location.href = "/web_src/login.html");
    try {
        const profile = await getProfile(user.uid);
        if (!profile) return (window.location.href = "/web_src/signup.html"); // never picked a username

        document.getElementById("profile-username").textContent = profile.username;
        renderStats(profile);
        document.getElementById("verify-banner").hidden = user.emailVerified; // Google accounts are pre-verified
        document.getElementById("profile-page").hidden = false;
    } catch (error) {
        friendlyError(error); // logs it
    }
});

// Fill the stat lines in profile.html from users/{uid}. Flask keeps the counters up to date
// (record_user_ping() in backend.py); this only displays them, as of page load.
//   - stat-days:     whole days since sign-up (createdAt is a Firestore Timestamp)
//   - stat-distance: totalDistanceKm as "X km (Y mi)"; miles use the same 0.621 as search results
//   - stat-pings:    pingsSent (failed pings count here but added 0 km)
// Missing values show as 0 rather than "undefined".
function renderStats(profile) {
    const MS_PER_DAY = 24 * 60 * 60 * 1000;
    const created = profile.createdAt?.toDate?.();
    const days = created ? Math.max(0, Math.floor((Date.now() - created) / MS_PER_DAY)) : 0;
    const km = Math.round(profile.totalDistanceKm || 0);
    const miles = Math.round(km * 0.621);

    document.getElementById("stat-days").textContent = days.toLocaleString();
    document.getElementById("stat-distance").textContent =
        `${km.toLocaleString()} km (${miles.toLocaleString()} mi)`;
    document.getElementById("stat-pings").textContent = (profile.pingsSent || 0).toLocaleString();
}

resendBtn.addEventListener("click", async () => {
    try {
        await sendEmailVerification(auth.currentUser);
        resendBtn.textContent = "Sent! Check your inbox.";
        resendBtn.disabled = true;
    } catch (error) {
        resendBtn.textContent = friendlyError(error);
    }
});
