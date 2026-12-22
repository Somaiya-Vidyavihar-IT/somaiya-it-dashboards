// Public configuration. OAuth Client ID is safe to publish; client secrets are not.
window.SOMAIYA_CONFIG = Object.freeze({
  googleClientId: "999197974175-pha6jti05qfs6hfr1qird7pklqgqe05s.apps.googleusercontent.com",
  // Campus monitoring servers (CCTV Monitoring and Network Monitoring), one entry per campus, in the order shown.
  // Two campuses may name the same server; it is read once. A blank address is not offered on that page.
  // Reachable only on the campus network or VPN; each server checks access against its own lists. Names only: this file is public.
  // networkCopy and cctvCopy: IDs of the Google Sheets with the view-only off-campus copy; blank means no copy.
  // The IDs are public. Google sharing on each sheet protects the data.
  campuses: Object.freeze([
    Object.freeze({code: "SVV", name: "Vidyavihar", cctv: "https://netmon.somaiya.edu:8443", network: "https://netmon.somaiya.edu:8443", networkCopy: "", cctvCopy: ""}),
    Object.freeze({code: "SAV", name: "Ayurvihar", cctv: "https://netmon.somaiya.edu:8443", network: "", networkCopy: "", cctvCopy: ""}) // until the SAV server is live
  ])
});
