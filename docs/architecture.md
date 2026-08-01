# AUBOT Vision architecture

The server is divided by responsibility so WebUI work cannot alter image
processing or the external warehouse contract.

```text
webui.py                         CLI composition and compatibility exports
web/http.py                      authenticated HTTP, JSON, MJPEG and static assets
web/application.py               monitoring, warehouse state and persistence
web/security.py                  session lifetime, cookies and login throttling
web/assets.py                    allow-listed package asset loader
web/page_bundle.py               static HTML entrypoint loader
web/monitoring.py                RTSP workers and per-camera lifecycle
web/presence.py                  tag observations -> warehouse matrix state
web/event_store.py               SQLite audit trail

web_assets/
├── app.html                     authenticated application structure
├── login.html                   authentication structure
├── app.css                      shared tokens, layout and components
├── login.css                    isolated login presentation
├── app.js                       application state, routing and polling
├── api.js                       HTTP client
├── i18n.js                      Vietnamese/English text and theme
├── camera-stream.js             preview connection lifecycle
├── camera-access.js             camera configuration authorization gate
├── camera-directory.js          camera management cards
├── camera-detail.js             camera form and the only ROI state machine
├── warehouse.js                 warehouse editor and matrix monitoring
└── login.js                     login interaction
```

Dependency direction is one way:

```text
HTML/CSS -> JavaScript feature modules -> HTTP API
                                         |
CLI -> HTTP adapter -> application service -> monitoring + presence + event store
                                           -> camera/detection
```

## Frontend ownership

Each feature has one owner:

- `app.js` owns the shared state, hash route, polling and connection health.
- `camera-stream.js` owns which preview streams are open and their revision URL.
- `camera-directory.js` owns the stable management-card DOM.
- `camera-detail.js` owns the camera editor and ROI states:
  `idle -> loading -> selecting -> saving -> idle`.
- `warehouse.js` owns grid generation, validation, persistence and state display.
- `i18n.js` owns all application translations and light/dark theme state.

Modules receive dependencies through their constructors. They do not replace
global functions or wrap a previous implementation.

## Guardrails

1. `webui.py` must remain a small CLI composition module.
2. HTML pages must contain no inline script, style or event handler.
3. Do not introduce `PAGE.replace`, global function overrides or feature code in
   the HTTP adapter.
4. Add RTSP behaviour only in `web/monitoring.py` and cover it with a worker test.
5. Add matrix-state rules only in `web/presence.py`. The public output remains
   row/column only and must not expose tag or camera identifiers.
6. Add HTTP endpoints only in `web/http.py`, with authorization and response tests.
7. A configuration save must refresh the affected camera without requiring F5.
8. Camera preview is operator-controlled; recognition workers continue in the
   background while preview is closed.

The architecture tests enforce these boundaries, including zero `PAGE.replace`,
zero inline handlers and one listener for every ROI action.
