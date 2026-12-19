// Where the dashboard finds the API, and how people sign in. The Terraform deployment
// replaces this file. An empty API base means "the server this page came from". Without
// BLUECONNECT_AUTH there is no sign-in, which is how the local dev server runs.
window.BLUECONNECT_API_BASE = "";
window.BLUECONNECT_AUTH = null;
