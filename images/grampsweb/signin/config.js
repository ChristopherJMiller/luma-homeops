// Gramps Web's own frontend settings, then (appended by the Dockerfile) our
// login page. Registration is off in the API; this hides the link to it, which
// the frontend would otherwise offer and only refuse at submit.
window.grampsjsConfig = {
  hideRegisterLink: true,
}
