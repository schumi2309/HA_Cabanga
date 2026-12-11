// ==UserScript==
// @name         Cabanga - Capture refresh_token
// @namespace    http://tampermonkey.net/
// @version      2.3
// @description  Affiche automatiquement le refresh_token Cabanga après connexion, pour l'intégration Home Assistant (demande un token « offline » qui survit aux redémarrages du serveur Cabanga)
// @match        https://app.cabanga.be/*
// @match        https://login.scolares.be/*
// @grant        none
// @run-at       document-start
// @inject-into  page
// ==/UserScript==

(function () {
  'use strict';

  console.log('[Cabanga capture] script chargé sur', window.location.href);

  // Demander un token « offline » (scope offline_access) ?
  // Depuis le 10/12/2026, Cabanga refuse ce scope : la connexion se termine
  // sur « Une erreur technique est survenue ». Laisser à false tant que
  // Cabanga ne l'autorise pas de nouveau.
  const DEMANDER_OFFLINE = false;

  // Petit bandeau visible pour confirmer que le script tourne (utile sur
  // iPhone, où la console n'est pas accessible).
  function showBanner(text) {
    const add = () => {
      const el = document.createElement('div');
      el.textContent = text;
      el.style.cssText =
        'position:fixed;top:0;left:0;right:0;z-index:2147483647;' +
        'background:#1b5e20;color:#fff;font:14px -apple-system,sans-serif;' +
        'padding:6px 10px;text-align:center;';
      document.documentElement.appendChild(el);
      setTimeout(() => el.remove(), 6000);
    };
    if (document.documentElement) add();
    else document.addEventListener('DOMContentLoaded', add);
  }
  showBanner('🔑 Capture token Cabanga active');

  // Demande un token « offline » (scope offline_access) au lieu d'un token de
  // session classique. Une session classique vit en mémoire côté Keycloak et
  // disparaît quand Cabanga redémarre ou met à jour son serveur
  // (« Session not active »). Un token offline est stocké en base et survit.
  if (
    DEMANDER_OFFLINE &&
    window.location.hostname === 'login.scolares.be' &&
    window.location.pathname.includes('/protocol/openid-connect/auth')
  ) {
    const url = new URL(window.location.href);
    const scope = url.searchParams.get('scope') || 'openid';
    if (!scope.split(' ').includes('offline_access')) {
      url.searchParams.set('scope', scope + ' offline_access');
      console.log('[Cabanga capture] ajout du scope offline_access');
      window.location.replace(url.toString());
      return;
    }
  }

  function tokenType(token) {
    try {
      let b64 = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      b64 += '='.repeat((4 - (b64.length % 4)) % 4);
      return JSON.parse(atob(b64)).typ || '?';
    } catch (e) {
      return '?';
    }
  }

  function handleTokenResponse(data) {
    if (data && data.refresh_token) {
      console.log('[Cabanga capture] refresh_token détecté !');
      const joursValidite = Math.round((data.refresh_expires_in || 0) / 86400);
      const typ = tokenType(data.refresh_token);
      const statut =
        typ === 'Offline'
          ? 'Type : Offline ✅ (survit aux redémarrages de Cabanga)'
          : 'Type : ' + typ + ' (token de session classique)';
      const message =
        'Refresh token Cabanga capturé — copie-le (Cmd+A puis Cmd+C) :\n\n' +
        statut + '\n' +
        'Expire dans : ' + (joursValidite > 0 ? joursValidite + ' jour(s)' : 'pas de limite fixe') + '\n';
      window.prompt(message, data.refresh_token);
    }
  }

  const originalFetch = window.fetch;
  window.fetch = function (...args) {
    return originalFetch.apply(this, args).then((response) => {
      const url = args[0] ? args[0].toString() : '';
      if (url.includes('/protocol/openid-connect/token')) {
        console.log('[Cabanga capture] requête token détectée via fetch:', url);
        response
          .clone()
          .json()
          .then(handleTokenResponse)
          .catch((e) => console.log('[Cabanga capture] erreur parsing fetch:', e));
      }
      return response;
    });
  };

  const OriginalXHR = window.XMLHttpRequest;
  function PatchedXHR() {
    const xhr = new OriginalXHR();
    const originalOpen = xhr.open;
    let requestUrl = '';

    xhr.open = function (method, url, ...rest) {
      requestUrl = url ? url.toString() : '';
      return originalOpen.call(xhr, method, url, ...rest);
    };

    xhr.addEventListener('load', function () {
      if (requestUrl.includes('/protocol/openid-connect/token')) {
        console.log('[Cabanga capture] requête token détectée via XHR:', requestUrl);
        try {
          const data = JSON.parse(xhr.responseText);
          handleTokenResponse(data);
        } catch (e) {
          console.log('[Cabanga capture] erreur parsing XHR:', e);
        }
      }
    });

    return xhr;
  }
  window.XMLHttpRequest = PatchedXHR;
})();
