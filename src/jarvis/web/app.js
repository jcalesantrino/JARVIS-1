"use strict";

const updateIntervalMs = 5 * 60 * 1000;
const tokenInput = document.querySelector("#token");
const startButton = document.querySelector("#start");
const stopButton = document.querySelector("#stop");
const statusText = document.querySelector("#status");
const lastUpdateText = document.querySelector("#last-update");

let watchId = null;
let refreshTimerId = null;
let token = "";
let lastAttemptAt = 0;
const tokenStorageKey = "jarvis-location-token";

function readSavedToken() {
  try {
    return window.localStorage.getItem(tokenStorageKey) || "";
  } catch {
    return "";
  }
}

function saveToken(value) {
  try {
    window.localStorage.setItem(tokenStorageKey, value);
  } catch {
    // Storage unavailable; the token will need to be entered next time.
  }
}

function forgetToken() {
  try {
    window.localStorage.removeItem(tokenStorageKey);
  } catch {
    // Nothing to forget.
  }
}

function setStatus(message) {
  statusText.textContent = message;
}

function formatTime(date) {
  return new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

async function checkServer() {
  try {
    const response = await fetch("/health", { cache: "no-store" });
    if (!response.ok) {
      throw new Error("Server health check failed");
    }
    setStatus("JARVIS server is reachable. Enter your token to start.");
  } catch {
    setStatus("Could not reach JARVIS. Check the server connection.");
  }
}

async function sendLocation(position) {
  const now = Date.now();
  if (!token || now - lastAttemptAt < updateIntervalMs) {
    return;
  }
  lastAttemptAt = now;
  setStatus("Sending the current location to JARVIS…");

  const payload = {
    latitude: position.coords.latitude,
    longitude: position.coords.longitude,
    accuracy_meters: Math.max(0, position.coords.accuracy),
    captured_at: new Date(position.timestamp).toISOString(),
  };

  try {
    const response = await fetch("/api/location", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      cache: "no-store",
    });
    const result = await response.json();
    if (response.status === 401) {
      forgetToken();
      setStatus("The token was rejected. Check it and start tracking again.");
      stopTracking();
      return;
    }
    if (!response.ok) {
      throw new Error("Location update failed");
    }
    if (!result.stored) {
      setStatus("JARVIS already has a newer location. Check the iPhone's date and time.");
      return;
    }

    const updatedAt = new Date();
    lastUpdateText.textContent =
      `Last sent ${formatTime(updatedAt)} · accuracy ±${Math.round(payload.accuracy_meters)} m`;
    setStatus("Tracking is on while this page stays open.");
  } catch {
    setStatus("Could not send location. JARVIS will retry on a later update.");
  }
}

function onLocation(position) {
  void sendLocation(position);
}

function onLocationError(error) {
  const messages = {
    1: "Location permission was denied. Allow location access in Safari settings.",
    2: "Your location is unavailable. Check GPS and network access.",
    3: "The location request timed out. Keep the page open and try again.",
  };
  setStatus(messages[error.code] || "Could not read the current location.");
}

function stopTracking() {
  if (watchId !== null) {
    navigator.geolocation.clearWatch(watchId);
    watchId = null;
  }
  if (refreshTimerId !== null) {
    window.clearInterval(refreshTimerId);
    refreshTimerId = null;
  }
  token = "";
  lastAttemptAt = 0;
  tokenInput.value = "";
  startButton.disabled = false;
  stopButton.disabled = true;
}

function requestCurrentLocation() {
  navigator.geolocation.getCurrentPosition(
    onLocation,
    onLocationError,
    { enableHighAccuracy: false, maximumAge: 0, timeout: 20000 },
  );
}

startButton.addEventListener("click", () => {
  if (!window.isSecureContext) {
    setStatus("Location tracking requires HTTPS. Open the secure server address.");
    return;
  }
  if (!navigator.geolocation) {
    setStatus("This browser does not support location access.");
    return;
  }
  const candidate = tokenInput.value.trim();
  if (candidate.length < 32) {
    setStatus("Enter the private location token (at least 32 characters).");
    tokenInput.focus();
    return;
  }
  token = candidate;
  saveToken(candidate);
  lastAttemptAt = 0;
  startButton.disabled = true;
  stopButton.disabled = false;
  setStatus("Waiting for location permission and a location fix…");
  watchId = navigator.geolocation.watchPosition(
    onLocation,
    onLocationError,
    { enableHighAccuracy: false, maximumAge: 0, timeout: 20000 },
  );
  refreshTimerId = window.setInterval(requestCurrentLocation, updateIntervalMs);
});

stopButton.addEventListener("click", () => {
  stopTracking();
  forgetToken();
  setStatus("Tracking stopped.");
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/service-worker.js").catch(() => {
      setStatus("Tracker works online, but offline installation support is unavailable.");
    });
  });
}

tokenInput.value = readSavedToken();
void checkServer();
