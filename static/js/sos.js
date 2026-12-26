// The alert goes out first, without waiting for GPS. The position follows as soon as there is one.
const button = document.getElementById("sos-button");
const statusLine = document.getElementById("sos-status");
const detail = document.getElementById("sos-detail");
const safeButton = document.getElementById("sos-safe");
let active = JSON.parse(document.getElementById("my-sos").textContent);
let sending = false;
let timer = null;
let locationProblem = false;

function show() {
  safeButton.hidden = !active;
  if (!active) {
    button.className = "";
    button.textContent = "SOS";
    statusLine.textContent = "Press to alert your circle";
    detail.textContent = "";
    return;
  }

  if (active.acknowledged_by) {
    button.className = "coming";
    button.textContent = "On the way";
    statusLine.textContent = `${active.acknowledged_by} is on the way to you`;
  } else {
    button.className = "sent";
    button.textContent = "Sent";
    statusLine.textContent = "Your SOS has been sent";
  }

  if (locationProblem) {
    detail.textContent = "Your location is not being shared. Allow location access for this site, or call and say where you are.";
  } else if (active.latitude === null) {
    detail.textContent = "Finding your location…";
  } else {
    detail.textContent = "Your location updates every 20 seconds while this page is open.";
  }
}

function position(options) {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) return reject(new Error("unsupported"));
    navigator.geolocation.getCurrentPosition((p) => resolve(p.coords), reject, options);
  });
}

async function findMe() {
  try {
    return await position({ enableHighAccuracy: true, timeout: 10000, maximumAge: 5000 });
  } catch {
    return position({ enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 });
  }
}

async function sendPosition() {
  let coords;
  try {
    coords = await findMe();
    locationProblem = false;
  } catch {
    locationProblem = true;
    show();
    return;
  }
  if (!active) return;
  const { latitude, longitude } = coords;
  try {
    await post("/api/sos", { latitude, longitude, is_breadcrumb: true });
    if (active) Object.assign(active, { latitude, longitude });
  } catch (error) {
    if (error.status === 409) stop(); // resolved by someone else
  }
  show();
}

function stream() {
  sendPosition();
  if (!timer) timer = setInterval(sendPosition, 20000);
}

function stop() {
  clearInterval(timer);
  timer = null;
  active = null;
  locationProblem = false;
  show();
}

// Tries four times, because a phone in trouble may have a poor connection.
async function sendAlert() {
  for (let attempt = 1; ; attempt++) {
    try {
      return await post("/api/sos");
    } catch (error) {
      if (attempt === 4 || error.status === 401) throw error;
      statusLine.textContent = "Connection problem, trying again…";
      await new Promise((resolve) => setTimeout(resolve, attempt * 1500));
    }
  }
}

function showFailure(error) {
  button.className = "failed";
  button.textContent = "Try again";
  statusLine.textContent = "Your alert was NOT sent";
  detail.textContent = error.status === 401
    ? "You are signed out. Reload this page and sign in."
    : "Check your connection and press again, or call for help.";
}

button.onclick = async () => {
  if (sending || active) return;
  sending = true;
  button.textContent = "Sending";
  statusLine.textContent = "Sending your alert…";
  if (navigator.vibrate) navigator.vibrate(200);
  try {
    const result = await sendAlert();
    active = { sos_id: result.sos_id, latitude: null };
    show();
    stream();
  } catch (error) {
    showFailure(error);
  } finally {
    sending = false;
  }
};

safeButton.onclick = async () => {
  try {
    await post("/api/sos/cancel");
    stop();
    toast("Your circle knows you are safe.");
  } catch {
    toast("Could not end the SOS. Please try again.", true);
  }
};

// Only react to my own SOS: someone else in the circle may need help at the same time.
stateListeners.push((latest) => {
  if (sending) return;
  const mine = latest.sos.find((event) => event.user_id === currentUserId);
  if (mine) {
    active = mine;
    if (!timer) stream();
    show();
  } else if (active) {
    stop();
    toast("Your SOS was resolved.");
  }
});

// Siren
const siren = document.getElementById("siren");
let sound = null;
siren.onclick = () => {
  if (sound) {
    clearInterval(sound.timer);
    sound.context.close();
    sound = null;
    siren.textContent = "Sound the siren";
    return;
  }
  const context = new (window.AudioContext || window.webkitAudioContext)();
  const tone = context.createOscillator();
  tone.type = "sawtooth";
  tone.frequency.value = 650;
  tone.connect(context.destination);
  tone.start();
  let high = true;
  sound = { context, timer: setInterval(() => {
    tone.frequency.exponentialRampToValueAtTime(high ? 1250 : 650, context.currentTime + 0.45);
    high = !high;
  }, 500) };
  siren.textContent = "Stop the siren";
};

show();
if (active) stream(); // keep sharing after a reload
