Title: Vite dev server startup
Source: https://vite.dev/config/server-options.html#server-strictport

## Port already in use
A Vite dev server can fail to start when the selected port is already in use. Strict port mode makes Vite stop when the configured port is unavailable. Check which local application is listening on the port named in the startup error. If that application should keep running, choose a different Vite port.
