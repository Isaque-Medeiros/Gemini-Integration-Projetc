/**
 * Copyright 2018 Google Inc. All Rights Reserved.
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *     http://www.apache.org/licenses/LICENSE-2.0
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

// If the loader is already loaded, just stop.
if (!self.define) {
  let registry = {};

  // Used for `eval` and `importScripts` where we can't get script URL by other means.
  // In both cases, it's safe to use a global var because those functions are synchronous.
  let nextDefineUri;

  const singleRequire = (uri, parentUri) => {
    uri = new URL(uri + ".js", parentUri).href;
    return registry[uri] || (
      
        new Promise(resolve => {
          if ("document" in self) {
            const script = document.createElement("script");
            script.src = uri;
            script.onload = resolve;
            document.head.appendChild(script);
          } else {
            nextDefineUri = uri;
            importScripts(uri);
            resolve();
          }
        })
      
      .then(() => {
        let promise = registry[uri];
        if (!promise) {
          throw new Error(`Module ${uri} didn’t register its module`);
        }
        return promise;
      })
    );
  };

  self.define = (depsNames, factory) => {
    const uri = nextDefineUri || ("document" in self ? document.currentScript.src : "") || location.href;
    if (registry[uri]) {
      // Module is already loading or loaded.
      return;
    }
    let exports = {};
    const require = depUri => singleRequire(depUri, uri);
    const specialDeps = {
      module: { uri },
      exports,
      require
    };
    registry[uri] = Promise.all(depsNames.map(
      depName => specialDeps[depName] || require(depName)
    )).then(deps => {
      factory(...deps);
      return exports;
    });
  };
}
define(['./workbox-7e5eb42b'], (function (workbox) { 'use strict';

  self.skipWaiting();
  workbox.clientsClaim();
  /**
   * The precacheAndRoute() method efficiently caches and responds to
   * requests for URLs in the manifest.
   * See https://goo.gl/S9QRab
   */
  workbox.precacheAndRoute([{
    "url": "pwa-maskable-512x512.png",
    "revision": "da35d03ebbf7c8b84a6ea4930886e2a1"
  }, {
    "url": "pwa-512x512.png",
    "revision": "4b57ab8a5f4312e56322199473ff3407"
  }, {
    "url": "pwa-192x192.png",
    "revision": "cf46998ea301abb4ec0a847c536d09c3"
  }, {
    "url": "logo-mark.svg",
    "revision": "765c92ae18f8e4bec6fc47d3908c8658"
  }, {
    "url": "index.html",
    "revision": "455eb43961c67af4857e82ea57f4d46f"
  }, {
    "url": "apple-touch-icon.png",
    "revision": "37ac934e2773c38f0c3c16220b71f9ad"
  }, {
    "url": "fonts/plus-jakarta-sans-500800-latin.woff2",
    "revision": "7660bd9909fb097989b19471a75f1b7a"
  }, {
    "url": "fonts/figtree-400800-latin.woff2",
    "revision": "202cfb54d4e66d1702404ade49339ceb"
  }, {
    "url": "assets/workbox-window.prod.es5-BBnX5xw4.js",
    "revision": null
  }, {
    "url": "assets/index-afvXRk3Z.js",
    "revision": null
  }, {
    "url": "assets/index-CRrqddFv.css",
    "revision": null
  }, {
    "url": "apple-touch-icon.png",
    "revision": "37ac934e2773c38f0c3c16220b71f9ad"
  }, {
    "url": "logo-mark.svg",
    "revision": "765c92ae18f8e4bec6fc47d3908c8658"
  }, {
    "url": "pwa-192x192.png",
    "revision": "cf46998ea301abb4ec0a847c536d09c3"
  }, {
    "url": "pwa-512x512.png",
    "revision": "4b57ab8a5f4312e56322199473ff3407"
  }, {
    "url": "pwa-maskable-512x512.png",
    "revision": "da35d03ebbf7c8b84a6ea4930886e2a1"
  }, {
    "url": "manifest.webmanifest",
    "revision": "0b8b4aa29f2c794959a3d730e21f57d1"
  }], {});
  workbox.cleanupOutdatedCaches();
  workbox.registerRoute(new workbox.NavigationRoute(workbox.createHandlerBoundToURL("index.html"), {
    denylist: [/^\/api\//, /^\/ws\//, /^\/ordem/]
  }));

}));
