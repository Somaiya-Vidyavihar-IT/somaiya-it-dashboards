// Public configuration. OAuth Client ID is safe to publish; client secrets are not.
window.SOMAIYA_CONFIG = Object.freeze({
  googleClientId: "646941247442-sbsrqotniv55htr9v51n5fj4592m9ko6.apps.googleusercontent.com",
  // Campus-only network collector API (Network Monitoring), e.g. "https://netmon.<campus-domain>:8443".
  // Reachable only on the campus network; access is checked by the API against the IT Network Team list.
  netmonApiBase: "https://netmon.somaiya.edu:8443"
});
