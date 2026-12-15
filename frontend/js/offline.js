"use strict";
document.getElementById("btn-de-novo").addEventListener("click", () => location.reload());
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
