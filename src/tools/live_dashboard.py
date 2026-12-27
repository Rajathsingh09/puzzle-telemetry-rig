"""Serve a local webcam and hardware-status dashboard for the puzzle rig.

Run on the Pi:
    cd ~/phase_1
    python3 src/tools/live_dashboard.py

The dashboard streams live frames and stores a local reference when an
operator requests one. Game records stay in the local data directory.
Keep the server on loopback and use an SSH tunnel for remote access.
"""

import argparse
import json
import sqlite3
import os
import sys
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml
from gpiozero import Button

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sensors.ultrasonic import HCSR04Reader
from datalog.journal import SessionJournal
from datalog.logger import ApproachEventLogger, SensorCalibrationLogger
from datalog.funnel import summarize as summarize_funnel
from vision.camera import CameraStream
from vision.activity import CameraActivityMonitor
from vision.verify import CompletionVerifier
from display.seven_segment import SessionDisplay

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Puzzle Rig Dashboard</title>
<style>
body { background: #f3f4f6; color: #172033; font: 16px system-ui, sans-serif; margin: 0; }
main { max-width: 1100px; margin: auto; padding: 24px; }
h1 { margin: 0 0 6px; } .hint { color: #526070; margin: 0 0 20px; }
.grid { display: grid; grid-template-columns: minmax(0, 2fr) minmax(260px, 1fr); gap: 18px; }
.card { background: white; border-radius: 12px; box-shadow: 0 1px 3px #0002; padding: 16px; }
img { background: #101826; border-radius: 8px; display: block; max-width: 100%; width: 100%; }
.reading { border-bottom: 1px solid #e5e7eb; padding: 13px 0; } .label { color: #526070; font-size: 14px; }
.value { font-size: 25px; font-weight: 700; margin-top: 3px; } .ok { color: #168046; } .warn { color: #b45309; }
button { background: #173e77; border: 0; border-radius: 7px; color: white; cursor: pointer; font: inherit; margin: 8px 6px 0 0; padding: 9px 12px; }
button:disabled { opacity: .55; cursor: wait; } .result { font-size: 16px; line-height: 1.45; margin-top: 10px; }
.detail { color: #526070; font-size: 14px; margin-top: 4px; }
ul { margin: 8px 0 0; padding-left: 20px; } footer { color: #526070; font-size: 13px; margin-top: 16px; }
@media (max-width: 760px) { .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<main>
<h1>Puzzle Telemetry Rig</h1>
<p class="hint">Live view only. No video is recorded. Keep the camera framed on the board and hands.</p>
<section class="card" style="margin-bottom:18px">
  <h2 style="margin:0 0 6px">Visitor funnel</h2>
  <div id="funnel-scope" class="detail">Reading recorded approaches...</div>
  <div id="funnel" style="display:flex;gap:12px;flex-wrap:wrap;margin-top:12px"></div>
  <div id="funnel-detail" class="detail"></div>
</section>
<div class="grid">
  <section class="card"><img id="live-frame" src="/frame.jpg" alt="Live puzzle webcam stream"><div id="camera-status" class="detail">Connecting to camera...</div></section>
  <section class="card">
    <div class="reading"><div class="label">Sensor 1</div><div id="sensor1" class="value">Waiting...</div><div id="sensor1-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Sensor 2</div><div id="sensor2" class="value">Waiting...</div><div id="sensor2-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Range calibration — rolling window before START</div><div id="range-calibration" class="value">COLLECTING</div><div id="range-calibration-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Visitor approach</div><div id="approach" class="value">WAITING</div><div id="approach-detail" class="detail">Waiting for a sustained nearby sensor reading.</div></div>
    <div class="reading"><div class="label">Puzzle-area camera activity</div><div id="activity" class="value">WAITING</div><div id="activity-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Stopwatch (limit switch)</div><div id="stopwatch" class="value">READY</div><div id="stopwatch-detail" class="detail">Press the limit switch to start.</div><div id="presence-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Group attempt</div><div id="attempt" class="value">—</div><div id="attempt-detail" class="detail">Hold the button for 2 seconds to pass to the next player.</div></div>
    <div class="reading"><div class="label">Limit switch (GPIO7 / physical pin 26)</div><div id="switch" class="value">Waiting...</div></div>
    <div class="reading"><div class="label">Physical display preview</div><div id="display-preview" class="value" style="white-space:pre-line; font-family:monospace">    </div><div id="display-detail" class="detail"></div></div>
    <div class="reading"><div class="label">Recent switch events</div><ul id="events"><li>None yet</li></ul></div>
    <div class="reading"><div class="label">T-puzzle completion</div>
      <button id="save-reference" onclick="runCheck('/api/reference/capture')">Save solved T reference</button>
      <button id="check-puzzle" onclick="runCheck('/api/reference/check')">Check current puzzle</button>
      <div id="verification" class="result">Waiting for a solved reference.</div>
    </div>
    <div class="reading"><div class="label">Sensor position calibration</div>
      <button onclick="captureCalibration('left')">Capture LEFT</button>
      <button onclick="captureCalibration('centre')">Capture CENTRE</button>
      <button onclick="captureCalibration('right')">Capture RIGHT</button>
      <div id="calibration-result" class="detail">Stand at a marked position for five seconds, then capture it.</div>
    </div>
  </section>
</div>
<footer id="updated">Connecting...</footer>
</main>
<script>
function distance(value, diagnostic) {
  if (diagnostic && diagnostic.result === 'disabled') return 'NOT CONNECTED';
  return value === null || value === undefined ? 'NO ECHO' : value.toFixed(1) + ' cm';
}
const liveFrame = document.querySelector('#live-frame');
const cameraStatus = document.querySelector('#camera-status');
function refreshCamera() {
  const next = new Image();
  next.onload = () => {
    liveFrame.src = next.src;
    cameraStatus.textContent = 'Live camera view';
  };
  next.onerror = () => { cameraStatus.textContent = 'Camera frame unavailable; retrying...'; };
  next.src = '/frame.jpg?t=' + Date.now();
}
function duration(value) {
  const total = Math.max(0, value || 0); const minutes = Math.floor(total / 60);
  return String(minutes).padStart(2, '0') + ':' + (total - minutes * 60).toFixed(1).padStart(4, '0');
}
function stopwatchText(session) {
  if (session.state === 'validating_start') return ['CHECKING START...', 'Confirming that the puzzle is not already complete.'];
  if (session.state === 'running') return ['TIMING ' + duration(session.elapsed_s), session.message || 'Press the limit switch again to check completion.'];
  if (session.state === 'verifying_stop') return ['CHECKING...', 'The timer continues if the T is incomplete.'];
  if (session.state === 'complete') {
    const verification = session.verification || {}; const outcome = verification.state || 'pending';
    return ['FINISHED ' + duration(session.elapsed_s), (session.message || outcome.toUpperCase()) + ' - saved as ' + (session.session_id || 'session') + '. Press again to start the next session.'];
  }
  return ['READY', session.message || 'Press the limit switch to start.'];
}
function attemptText(session) {
  if (!session.attempt_number) return ['—', 'No active group session.'];
  if (session.state === 'ready') return ['LAST ATTEMPT', 'Saved attempt time ' + duration(session.attempt_elapsed_s) + '. No timer is running.'];
  if (session.state === 'complete') return ['ATTEMPTS ' + session.attempt_number, session.attempt_number + ' player attempt(s) recorded for this group.'];
  return ['ATTEMPT ' + session.attempt_number, 'Current attempt ' + duration(session.attempt_elapsed_s) + '. Hold the button for 2 seconds to pass.'];
}
function approachText(approach) {
  if (approach.state === 'approached') {
    const closest = approach.min_distance_cm === null ? '' : '; closest ' + approach.min_distance_cm.toFixed(1) + ' cm';
    return ['APPROACH DETECTED', 'Sensor ' + approach.sensors.join(', ') + closest + '. The next valid start will be linked to it.'];
  }
  if (approach.state === 'detecting') return ['DETECTING...', 'Waiting for sustained proximity.'];
  return ['WAITING', 'Waiting for a sustained nearby sensor reading.'];
}
function calibrationText(calibration, layout) {
  if (!calibration || !calibration.samples) return ['COLLECTING', 'Waiting for valid sensor readings.'];
  const mean = calibration.mean_nearest_cm === null ? '—' : calibration.mean_nearest_cm.toFixed(1) + ' cm';
  const median = calibration.median_nearest_cm === null ? '—' : calibration.median_nearest_cm.toFixed(1) + ' cm';
  const geometry = layout ? ' Sensors ' + layout.spacing_cm.toFixed(1) + ' cm apart; target width ' + layout.zone_width_cm.toFixed(1) + ' cm.' : '';
  return ['MEDIAN ' + median, calibration.samples + ' valid nearest-sensor samples over ' + calibration.window_s + ' s; mean ' + mean + '.' + geometry];
}
function verificationText(verification) {
  const result = verification.last_result;
  if (!verification.reference_saved || result.state === 'reference_required') return 'Save a clean solved-T reference first.';
  if (result.state === 'reference_saved') return 'Reference saved. Move the pieces, then select Check current puzzle.';
  if (result.state === 'complete' || result.state === 'incomplete') {
    if (result.message) return result.state.toUpperCase() + ' - ' + result.message;
    return result.state.toUpperCase() + ' - shape score ' + result.shape_score + ', area ratio ' + result.area_ratio +
      (result.silhouette_overlap === undefined ? '' : ', outline overlap ' + result.silhouette_overlap);
  }
  return result.message || 'Unable to check the puzzle.';
}
function funnelCard(label, count, detail) {
  const box = document.createElement('div');
  box.style = 'background:#f3f4f6;border-radius:8px;padding:12px;flex:1;min-width:145px';
  const heading = document.createElement('div'); heading.className = 'label'; heading.textContent = label;
  const value = document.createElement('div'); value.className = 'value'; value.textContent = count;
  const hint = document.createElement('div'); hint.className = 'detail'; hint.textContent = detail;
  box.append(heading, value, hint); return box;
}
function percentage(value) { return value === null ? '—' : value.toFixed(1) + '%'; }
async function refreshFunnel() {
  try {
    const response = await fetch('/api/funnel', {cache:'no-store'});
    if (!response.ok) throw new Error('Funnel data unavailable');
    const f = await response.json();
    const container = document.querySelector('#funnel'); container.replaceChildren();
    container.append(
      funnelCard('CAME NEAR', f.approaches, 'recorded approach episodes'),
      funnelCard('STARTED', f.accepted_starts, percentage(f.engagement_pct) + ' of approaches'),
      funnelCard('COMPLETED', f.completed, percentage(f.completion_given_start_pct) + ' of starts'),
      funnelCard('ABANDONED', f.abandoned, percentage(f.abandonment_given_start_pct) + ' of starts')
    );
    document.querySelector('#funnel-scope').textContent = f.first_approach
      ? 'Recorded approach cohort: ' + f.first_approach + ' to ' + f.last_approach
      : 'No saved approach episodes yet.';
    document.querySelector('#funnel-detail').textContent =
      f.pass_bys + ' approaches without a linked start; ' + f.unresolved_starts + ' starts without a final outcome (' +
      (f.active_starts || 0) + ' active, ' + (f.interrupted_starts || 0) + ' interrupted). ' +
      f.unlinked_historical_sessions + ' unlinked sessions with unknown start source. Benchmark: ' +
      Math.round(f.timeout_s / 60) + ' min; ' + f.abandoned_at_current_timeout +
      ' historical matched abandonments explicitly logged at this limit. Median approach to START: ' +
      (f.median_approach_to_start_s === null ? '—' : f.median_approach_to_start_s + ' s') + '.' +
      ' Linked starts: ' + (f.camera_starts || 0) + ' camera, ' + (f.button_starts || 0) + ' button.' +
      ' Camera sessions without a sonar approach: ' + (f.unlinked_camera_sessions || 0) +
      ' (' + (f.unlinked_camera_completed || 0) + ' completed, ' + (f.unlinked_camera_abandoned || 0) +
      ' abandoned). Button sessions without a sonar approach: ' + (f.unlinked_button_sessions || 0) + '.' +
      (f.ambiguous_linked_ids || f.invalid_outcome_rows
        ? ' Records under review: ' + f.ambiguous_linked_ids + ' ambiguous session IDs, ' +
          f.invalid_outcome_rows + ' invalid outcomes.' : '');
  } catch (error) { document.querySelector('#funnel-scope').textContent = error.message; }
}
async function refresh() {
  try {
    const status = await (await fetch('/api/status', {cache: 'no-store'})).json();
    for (const number of [1, 2]) {
      const info = (status.sensor_diagnostics || {})['Sensor ' + number];
      document.querySelector('#sensor' + number).textContent = distance(status.sensors['Sensor ' + number], info);
      if (info) {
        document.querySelector('#sensor' + number + '-detail').textContent = info.result === 'disabled'
          ? 'This sensor channel is disabled in config.'
          : 'Trig GPIO' + info.trigger + ' / Echo GPIO' + info.echo + ': ' + info.result.replaceAll('_', ' ');
      }
    }
    const calibration = calibrationText(status.range_calibration, status.sensor_layout);
    document.querySelector('#range-calibration').textContent = calibration[0];
    document.querySelector('#range-calibration-detail').textContent = calibration[1];
    const display = status.display || {};
    const digits = display.text || '    ';
    document.querySelector('#display-preview').textContent = display.colon ? digits.slice(0, 2) + ':' + digits.slice(2) : digits;
    document.querySelector('#display-detail').textContent = display.message || 'Display unavailable';
    const approach = approachText(status.approach); const approachBox = document.querySelector('#approach');
    approachBox.textContent = approach[0]; approachBox.className = 'value ' + (status.approach.state === 'approached' ? 'ok' : '');
    document.querySelector('#approach-detail').textContent = approach[1];
    const stopwatch = stopwatchText(status.session); const stopwatchBox = document.querySelector('#stopwatch');
    stopwatchBox.textContent = stopwatch[0]; stopwatchBox.className = 'value ' + (status.session.state === 'running' ? 'ok' : '');
    document.querySelector('#stopwatch-detail').textContent = stopwatch[1];
    if (status.session.state === 'running') {
      document.querySelector('#stopwatch-detail').textContent += ' Started by ' + (status.session.start_source || 'button') + '.' +
        (status.session.baseline_exceeded ? ' Ten-minute benchmark passed; timing continues while engagement is detected.' : '');
    }
    const activity = status.camera_activity || {};
    document.querySelector('#activity').textContent = (activity.state || 'disabled').replaceAll('_', ' ').toUpperCase();
    document.querySelector('#activity-detail').textContent = activity.message ||
      'Movement ' + ((activity.motion_ratio || 0) * 100).toFixed(1) + '% of the puzzle area. Sustained activity can start a session; a solved T must stay still for ' + (activity.completion_hold_s || 3) + ' s.';
    const presence = status.session.presence || {};
    let presenceMessage = '';
    if (presence.active && presence.timeout_s > 0) {
      if (presence.camera_active) presenceMessage = 'Camera activity is keeping this session active.';
      else if (presence.state === 'present') presenceMessage = 'Visitor detected within ' + presence.range_cm + ' cm.';
      else if (presence.state === 'detecting') presenceMessage = 'Checking a nearby reading before cancelling the absence countdown.';
      else if (presence.state === 'absent') presenceMessage = 'Nobody detected. Session closes in ' + Math.ceil(presence.remaining_s) + ' s unless someone returns.';
      else presenceMessage = 'Presence uncertain: ' + (presence.message || 'waiting for fresh sensor readings') + '. Early abandonment is paused.';
    }
    document.querySelector('#presence-detail').textContent = presenceMessage;
    const attempt = attemptText(status.session);
    document.querySelector('#attempt').textContent = attempt[0];
    document.querySelector('#attempt-detail').textContent = attempt[1];
    const switchBox = document.querySelector('#switch');
    switchBox.textContent = status.switch.pressed ? 'PRESSED (closed to GND)' : 'RELEASED (open)';
    switchBox.className = 'value ' + (status.switch.pressed ? 'ok' : 'warn');
    const events = document.querySelector('#events'); events.replaceChildren();
    (status.switch.events.length ? status.switch.events : ['None yet']).forEach((item) => {
      const row = document.createElement('li'); row.textContent = item; events.appendChild(row);
    });
    const result = document.querySelector('#verification'); result.textContent = verificationText(status.verification);
    result.className = 'result ' + (status.verification.last_result.state === 'complete' ? 'ok' : 'warn');
    document.querySelector('#updated').textContent = 'Updated ' + status.updated;
  } catch (_) { document.querySelector('#updated').textContent = 'Waiting for hardware status...'; }
}
async function runCheck(path) {
  const buttons = document.querySelectorAll('button'); buttons.forEach((button) => button.disabled = true);
  try {
    const response = await fetch(path, {method: 'POST'});
    if (!response.ok) throw new Error((await response.json()).message || 'Request failed');
    await refresh();
  } catch (error) { document.querySelector('#verification').textContent = error.message; }
  finally { buttons.forEach((button) => button.disabled = false); }
}
async function captureCalibration(position) {
  const result = document.querySelector('#calibration-result');
  try {
    const response = await fetch('/api/calibration/capture?position=' + encodeURIComponent(position), {method: 'POST'});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.message || 'Capture failed');
    result.textContent = position.toUpperCase() + ' saved: S1 ' + payload.sensor1_samples + ' samples, S2 ' + payload.sensor2_samples + ' samples.';
  } catch (error) { result.textContent = error.message; }
}
refreshCamera(); setInterval(refreshCamera, 750);
refresh(); setInterval(refresh, 400);
refreshFunnel(); setInterval(refreshFunnel, 10000);
</script>
</body></html>"""


def load_config() -> dict:
    with (Path(__file__).parents[1] / "config.yaml").open() as config_file:
        return yaml.safe_load(config_file)


class ApproachTracker:
    """Fuse both sensors into one approach and record its engagement outcome."""

    def __init__(self, session_config: dict, event_logger: ApproachEventLogger | SessionJournal | None = None):
        self._threshold_cm = session_config["approach_cm"]
        self._hold_s = session_config["approach_hold_s"]
        self._reset_s = session_config["approach_reset_s"]
        self._event_logger = event_logger
        self._event_lock = threading.Lock()
        self._pending_events = deque()
        self._lock = threading.Lock()
        self._candidate_started = None
        self._candidate_started_at = None
        self._candidate_sensors: set[str] = set()
        self._candidate_min_distance = None
        self._approach = None
        self._last_near = None
        self._waiting_for_clear = False
        self._last_log_error = None

    @staticmethod
    def _distance_fields(snapshot: dict | None) -> dict:
        snapshot = snapshot or {}

        def formatted(name: str) -> str:
            value = snapshot.get(name)
            return "" if value is None else f"{value:.1f}"

        return {
            "start_sensor1_cm": formatted("sensor1_cm"),
            "start_sensor2_cm": formatted("sensor2_cm"),
            "pre_start_mean_cm": formatted("mean_nearest_cm"),
            "pre_start_median_cm": formatted("median_nearest_cm"),
            "pre_start_samples": snapshot.get("samples", ""),
        }

    def _save_event(self, row: dict | None) -> None:
        if self._event_logger is None:
            return
        with self._event_lock:
            if row is not None:
                self._pending_events.append(row)
            while self._pending_events:
                try:
                    self._event_logger.append(self._pending_events[0])
                except Exception as exc:
                    self._last_log_error = str(exc)
                    return
                self._pending_events.popleft()
                self._last_log_error = None

    def retry_events(self) -> None:
        self._save_event(None)

    def _event_row(
        self, approach: dict, outcome: str, ended_at: datetime, ended_monotonic: float,
        session_id: str = "", engagement_at: datetime | None = None,
        engagement_monotonic: float | None = None, distance_snapshot: dict | None = None,
        engagement_source: str = "button",
    ) -> dict:
        engaged_s = ""
        if engagement_monotonic is not None:
            engaged_s = f"{max(0, engagement_monotonic - approach['approach_monotonic']):.1f}"
        return {
            "approach_id": approach["id"],
            "approach_ts": approach["approach_ts"],
            "end_ts": ended_at.isoformat(timespec="seconds"),
            "outcome": outcome,
            "session_id": session_id,
            "engagement_ts": "" if engagement_at is None else engagement_at.isoformat(timespec="seconds"),
            "approach_to_engagement_s": engaged_s,
            "presence_s": f"{max(0, ended_monotonic - approach['approach_monotonic']):.1f}",
            "sensors": "|".join(approach["sensors"]),
            "min_distance_cm": f"{approach['min_distance_cm']:.1f}",
            **self._distance_fields(distance_snapshot),
            "engagement_source": engagement_source if outcome == "engaged" else "",
            "notes": f"{engagement_source} start accepted" if outcome == "engaged" else "zone cleared without START",
        }

    def update(self, readings: dict[str, float | None]) -> None:
        now = time.monotonic()
        near = {name: value for name, value in readings.items() if value is not None and value <= self._threshold_cm}
        event_row = None
        with self._lock:
            if self._waiting_for_clear:
                if near:
                    self._last_near = now
                elif self._last_near is not None and now - self._last_near >= self._reset_s:
                    self._waiting_for_clear = False
                    self._last_near = None
                return

            if self._approach is not None:
                if near:
                    self._last_near = now
                    return
                elif self._last_near is not None and now - self._last_near >= self._reset_s:
                    approach = self._approach
                    ended_monotonic = self._last_near
                    event_row = self._event_row(
                        approach, "pass_by", datetime.now(), ended_monotonic,
                    )
                    self._approach = None
                    self._last_near = None
                else:
                    return

            if event_row is None:
                if not near:
                    self._candidate_started = None
                    self._candidate_started_at = None
                    self._candidate_sensors.clear()
                    self._candidate_min_distance = None
                    return

                if self._candidate_started is None:
                    self._candidate_started = now
                    self._candidate_started_at = datetime.now()
                    self._candidate_sensors = set(near)
                    self._candidate_min_distance = min(near.values())
                else:
                    self._candidate_sensors.update(near)
                    self._candidate_min_distance = min(self._candidate_min_distance, min(near.values()))

                if now - self._candidate_started >= self._hold_s:
                    self._approach = {
                        "id": f"{self._candidate_started:.6f}",
                        "approach_ts": self._candidate_started_at.isoformat(timespec="seconds"),
                        "approach_monotonic": self._candidate_started,
                        "sensors": sorted(self._candidate_sensors),
                        "min_distance_cm": self._candidate_min_distance,
                    }
                    if isinstance(self._event_logger, SessionJournal):
                        detected = self._event_row(self._approach, "interrupted", datetime.now(), now)
                        detected.update(end_ts="", presence_s="", notes="Approach recovered before an outcome was observed.")
                        try:
                            self._event_logger.remember_approach(detected)
                        except Exception as exc:
                            self._last_log_error = str(exc)
                    self._last_near = now
                    self._candidate_started = None
                    self._candidate_started_at = None
                    self._candidate_sensors.clear()
                    self._candidate_min_distance = None
        self._save_event(event_row)

    def snapshot(self) -> dict | None:
        with self._lock:
            if self._approach is None:
                return None
            return self._approach.copy()

    def consume(
        self, approach_id: str | None, engagement_at: datetime | None = None,
        engagement_monotonic: float | None = None, session_id: str = "",
        distance_snapshot: dict | None = None,
        engagement_source: str = "button",
        persist_start=None,
    ) -> dict | None:
        event_row = None
        with self._lock:
            if self._approach is None or self._approach["id"] != approach_id:
                if persist_start:
                    persist_start(None, None)
                return None
            approach = self._approach
            engagement_at = engagement_at or datetime.now()
            engagement_monotonic = engagement_monotonic or time.monotonic()
            event_row = self._event_row(
                approach, "engaged", engagement_at, engagement_monotonic,
                session_id, engagement_at, engagement_monotonic, distance_snapshot, engagement_source,
            )
            if persist_start:
                persist_start(approach, event_row)
            self._approach = None
            self._waiting_for_clear = True
            self._last_near = engagement_monotonic
        if persist_start is None:
            self._save_event(event_row)
        return approach

    def clear_candidate(self) -> None:
        """Drop any in-progress candidate. Called while a session is active so a
        bystander's proximity during one visitor's solve cannot become the
        approach attached to the NEXT visitor's session."""
        with self._lock:
            self._candidate_started = None
            self._candidate_started_at = None
            self._candidate_sensors.clear()
            self._candidate_min_distance = None

    def status(self) -> dict:
        with self._lock:
            if self._approach is not None:
                return {"state": "approached", "sensors": self._approach["sensors"], "min_distance_cm": self._approach["min_distance_cm"], "log_error": self._last_log_error}
            state = "resetting" if self._waiting_for_clear else ("detecting" if self._candidate_started is not None else "waiting")
            return {"state": state, "sensors": [], "min_distance_cm": None, "log_error": self._last_log_error}


class HardwareMonitor:
    """Poll both sensors in sequence and expose the current GPIO state."""

    def __init__(self, config: dict, approach_tracker: ApproachTracker, on_switch_press=None,
                 on_handoff=None, session_active=None, can_handoff=None, on_presence_sample=None):
        pins = config["pins"]
        test_config = config["sensor_test"]
        self._interval = test_config["sample_interval_s"]
        self._pre_start_window_s = config["session"].get("pre_start_window_s", 5)
        self._handoff_hold_s = config["session"].get("handoff_hold_s", 2.0)
        self._sensor_layout = config.get("sensor_layout", {}).copy()
        enabled = set(config.get("sensors", {}).get("enabled", [1, 2]))
        self._readers = {}
        for number in (1, 2):
            if number not in enabled:
                continue
            self._readers[f"Sensor {number}"] = HCSR04Reader(
                pins[f"sensor{number}_trigger"], pins[f"sensor{number}_echo"],
                test_config["echo_timeout_s"], test_config["max_distance_cm"],
                test_config.get("min_distance_cm", 2),
            )
        self._switch = Button(pins["limit_switch"], pull_up=True, bounce_time=test_config["switch_bounce_s"])
        self._lock = threading.Lock()
        self._readings = {f"Sensor {number}": None for number in (1, 2)}
        self._diagnostics = {
            f'Sensor {number}': {'trigger': pins[f'sensor{number}_trigger'],
                                'echo': pins[f'sensor{number}_echo'],
                                'result': 'waiting' if number in enabled else 'disabled'}
            for number in (1, 2)
        }
        self._events: deque[str] = deque(maxlen=5)
        self._distance_samples: deque[tuple[float, dict[str, float | None]]] = deque()
        self._running = threading.Event()
        self._thread = None
        self._on_switch_press = on_switch_press
        self._on_handoff = on_handoff
        self._approach_tracker = approach_tracker
        self._session_active = session_active
        self._can_handoff = can_handoff
        self._on_presence_sample = on_presence_sample
        self._pressed_at = None
        self._switch.when_pressed = self._handle_switch_press
        self._switch.when_released = self._handle_switch_release

    def _handle_switch_press(self) -> None:
        self._record_switch_event("PRESSED")
        with self._lock:
            self._pressed_at = time.monotonic()

    def _handle_switch_release(self) -> None:
        released_at = time.monotonic()
        with self._lock:
            pressed_at = self._pressed_at
            self._pressed_at = None
        held_s = 0 if pressed_at is None else max(0, released_at - pressed_at)
        self._record_switch_event(f"RELEASED ({held_s:.1f}s)")
        snapshot = self.distance_snapshot(released_at)
        handoff_allowed = self._can_handoff is not None and self._can_handoff()
        if held_s >= self._handoff_hold_s and handoff_allowed and self._on_handoff is not None:
            self._record_switch_event("HANDOFF")
            self._on_handoff(snapshot)
        elif self._on_switch_press is not None:
            self._on_switch_press(snapshot)

    def _record_switch_event(self, event: str) -> None:
        with self._lock:
            self._events.append(f"{time.strftime('%H:%M:%S')} {event}")

    def start(self) -> None:
        self._running.set()
        self._thread = threading.Thread(target=self._poll, name="hardware-poll", daemon=True)
        self._thread.start()

    def _poll(self) -> None:
        while self._running.is_set():
            readings = {}
            diagnostics = {}
            for name, reader in self._readers.items():
                try:
                    reading = reader.read_cm()
                    diagnostic = reader.last_diagnostic
                except Exception as exc:  # Keep software errors distinct from a missing echo.
                    reading = None
                    diagnostic = f'reader_error: {type(exc).__name__}: {exc}'
                with self._lock:
                    self._readings[name] = reading
                    self._diagnostics[name]['result'] = diagnostic
                readings[name] = reading
                diagnostics[name] = diagnostic
                time.sleep(self._interval)
            sampled_at = time.monotonic()
            with self._lock:
                self._distance_samples.append((sampled_at, readings.copy()))
                cutoff = sampled_at - self._pre_start_window_s
                while self._distance_samples and self._distance_samples[0][0] < cutoff:
                    self._distance_samples.popleft()
            if self._on_presence_sample is not None:
                self._on_presence_sample(readings, diagnostics)
            # Approach tracking is gated to pre-session states (READY / START CHECK):
            # while a session runs, nearby readings must not seed the next session's approach.
            if self._session_active is not None and self._session_active():
                self._approach_tracker.clear_candidate()
            else:
                self._approach_tracker.update(readings)

    def status(self) -> dict:
        with self._lock:
            readings = self._readings.copy()
            events = list(self._events)
            diagnostics = {name: info.copy() for name, info in self._diagnostics.items()}
        return {
            "sensors": readings,
            "sensor_diagnostics": diagnostics,
            "approach": self._approach_tracker.status(),
            "range_calibration": self.distance_snapshot(),
            "sensor_layout": self._sensor_layout,
            "switch": {
                "pressed": self._switch.is_pressed,
                "events": events,
                "handoff_hold_s": self._handoff_hold_s,
            },
            "updated": time.strftime("%H:%M:%S"),
        }

    def distance_snapshot(self, now: float | None = None) -> dict:
        """Summarise valid distances immediately before a start."""
        if now is None:
            now = time.monotonic()
        window_s = getattr(self, "_pre_start_window_s", 5)
        with self._lock:
            samples = [(when, values.copy()) for when, values in getattr(self, "_distance_samples", ())
                       if 0 <= now - when <= window_s]
        latest = samples[-1][1] if samples else {}
        nearest = []
        by_sensor = {"Sensor 1": [], "Sensor 2": []}
        for _, values in samples:
            for name in by_sensor:
                value = values.get(name)
                if value is not None:
                    by_sensor[name].append(value)
            valid = [value for value in values.values() if value is not None]
            if valid:
                nearest.append(min(valid))
        result = {
            "window_s": window_s,
            "samples": len(nearest),
            "sensor1_cm": latest.get("Sensor 1"),
            "sensor2_cm": latest.get("Sensor 2"),
            "mean_nearest_cm": statistics.fmean(nearest) if nearest else None,
            "median_nearest_cm": statistics.median(nearest) if nearest else None,
        }
        for number in (1, 2):
            values = by_sensor[f"Sensor {number}"]
            result[f"sensor{number}_samples"] = len(values)
            result[f"sensor{number}_mean_cm"] = statistics.fmean(values) if values else None
            result[f"sensor{number}_median_cm"] = statistics.median(values) if values else None
        return result

    def capture_calibration(self, position: str, logger: SensorCalibrationLogger) -> dict:
        if position not in {"left", "centre", "right"}:
            raise ValueError("position must be left, centre or right")
        snapshot = self.distance_snapshot()
        row = {
            "captured_ts": datetime.now().isoformat(timespec="seconds"),
            "position": position,
            "sensor1_mean_cm": snapshot["sensor1_mean_cm"],
            "sensor1_median_cm": snapshot["sensor1_median_cm"],
            "sensor1_samples": snapshot["sensor1_samples"],
            "sensor2_mean_cm": snapshot["sensor2_mean_cm"],
            "sensor2_median_cm": snapshot["sensor2_median_cm"],
            "sensor2_samples": snapshot["sensor2_samples"],
            "nearest_mean_cm": snapshot["mean_nearest_cm"],
            "nearest_median_cm": snapshot["median_nearest_cm"],
            "nearest_samples": snapshot["samples"],
        }
        logger.append(row)
        return row

    def stop(self) -> None:
        self._running.clear()
        if self._thread is not None:
            self._thread.join(timeout=2)
        for reader in self._readers.values():
            reader.close()
        self._switch.close()


class StopwatchSession:
    """A start press must see an incomplete puzzle; a stop press must see a complete T."""

    def __init__(
        self, camera: CameraStream, verifier: CompletionVerifier, journal: SessionJournal,
        approach_tracker: ApproachTracker, safety_timeout_s: float,
        presence_timeout_s: float = 0, presence_range_cm: float = 80, presence_sample_max_age_s: float = 3,
        presence_hold_s: float = 1,
        camera_activity_config: dict | None = None,
    ):
        self._camera = camera
        self._verifier = verifier
        self._journal = journal
        self._pending_outcome = None
        self._approach_tracker = approach_tracker
        self._safety_timeout_s = safety_timeout_s
        self._presence_timeout_s = presence_timeout_s
        self._presence_range_cm = presence_range_cm
        self._presence_sample_max_age_s = presence_sample_max_age_s
        self._presence_hold_s = presence_hold_s
        self._presence_candidate_since = None
        self._presence_sample_at = None
        self._presence_state = "unknown"
        self._presence_message = "waiting for sensor readings"
        self._absence_since = None
        self._max_frame_age_s = (camera_activity_config or {}).get("max_frame_age_s", 2)
        self._activity_config = camera_activity_config if camera_activity_config and camera_activity_config.get("enabled") else {}
        self._camera_sample_at = None
        self._camera_moving = False
        self._last_engaged_at = None
        self._auto_start_after = 0
        self._auto_complete_since = None
        self._auto_checked_at = 0
        self._start_source = "button"
        self._camera_motion_frames = 0
        self._post_baseline_motion_frames = 0
        self._sensor_near_samples = 0
        self._lock = threading.RLock()
        self._state = "ready"
        self._message = ""
        self._feedback_revision = 0
        self._started_at = None
        self._started_monotonic = None
        self._stopped_at = None
        self._elapsed_s = None
        self._verification = None
        self._session_id = None
        self._approach = None
        self._attempt_number = 0
        self._attempt_started_at = None
        self._attempt_started_monotonic = None
        self._attempt_start_distances = None
        self._attempt_elapsed_s = None
        threading.Thread(target=self._watch_timeout, name="session-watchdog", daemon=True).start()

    @staticmethod
    def _distance_log_fields(snapshot: dict | None) -> dict:
        snapshot = snapshot or {}

        def formatted(name: str) -> str:
            value = snapshot.get(name)
            return "" if value is None else f"{value:.1f}"

        return {
            "start_sensor1_cm": formatted("sensor1_cm"),
            "start_sensor2_cm": formatted("sensor2_cm"),
            "start_nearest_cm": "" if not any(snapshot.get(f"sensor{n}_cm") is not None for n in (1, 2))
            else f"{min(snapshot[f'sensor{n}_cm'] for n in (1, 2) if snapshot.get(f'sensor{n}_cm') is not None):.1f}",
            "pre_start_mean_cm": formatted("mean_nearest_cm"),
            "pre_start_median_cm": formatted("median_nearest_cm"),
            "pre_start_samples": snapshot.get("samples", ""),
        }

    def is_active(self) -> bool:
        """True while a visitor's session is in progress (TIMING / STOP CHECK)."""
        with self._lock:
            return self._state in {"running", "verifying_stop", "saving_complete", "saving_abandoned"}

    def can_handoff(self) -> bool:
        with self._lock:
            return self._state == "running"

    def _camera_engaged_locked(self, now: float) -> bool:
        return (self._camera_moving and self._camera_sample_at is not None
                and now - self._camera_sample_at <= self._activity_config.get("max_frame_age_s", 2))

    def _activity_fields(self, elapsed_s: float, stop_source: str) -> dict:
        return {
            "start_source": self._start_source, "stop_source": stop_source,
            "baseline_exceeded": "yes" if elapsed_s >= self._safety_timeout_s else "no",
            "post_baseline_s": f"{max(0, elapsed_s - self._safety_timeout_s):.1f}",
            "camera_motion_frames": self._camera_motion_frames,
            "post_baseline_motion_frames": self._post_baseline_motion_frames,
            "sensor_near_samples": self._sensor_near_samples,
        }

    def on_camera_activity(self, sample: dict, jpeg: bytes | None, distance_provider=None) -> None:
        now = time.monotonic()
        with self._lock:
            self._camera_sample_at = now
            self._camera_moving = bool(sample.get("moving"))
            active = self._state in {"running", "verifying_stop"}
            if self._camera_moving:
                self._absence_since = None
                self._last_engaged_at = now
                self._auto_complete_since = None
                if active:
                    self._camera_motion_frames += 1
                    if now - self._started_monotonic >= self._safety_timeout_s:
                        self._post_baseline_motion_frames += 1
            if sample.get("state") not in {"quiet", "moving"}:
                self._auto_complete_since = None
            start = (sample.get("trigger") and jpeg is not None and self._state in {"ready", "complete"}
                     and now >= self._auto_start_after)
            if start:
                self._auto_start_after = now + self._activity_config.get("start_retry_s", 3)
            check = (self._state == "running" and self._activity_config.get("auto_finish", False)
                     and sample.get("state") == "quiet" and jpeg is not None
                     and sample.get("still_s", 0) >= self._activity_config.get("quiet_before_check_s", 0.5)
                     and now - self._auto_checked_at >= self._activity_config.get("completion_check_interval_s", 0.5))
            if check:
                self._auto_checked_at = now
                session_id = self._session_id
        if start:
            snapshot = None if distance_provider is None else distance_provider()
            self.on_switch_press(snapshot, source="camera", start_only=True, frame=jpeg)
            return
        if not check:
            return
        verification = self._check_frame(jpeg)
        with self._lock:
            if self._state != "running" or self._session_id != session_id:
                return
            if verification.get("state") != "complete":
                self._auto_complete_since = None
                return
            if self._auto_complete_since is None:
                self._auto_complete_since = now
            if now - self._auto_complete_since < self._activity_config.get("completion_hold_s", 3):
                return
            elapsed_s = now - self._started_monotonic
            self._state = "verifying_stop"
            self._elapsed_s = elapsed_s
            self._message = "Stable solved T detected. Saving completion."
        self._verify_stop(elapsed_s, jpeg, session_id,
                          source="camera", checked=verification)

    def on_presence_sample(self, readings: dict, diagnostics: dict) -> None:
        """Use either healthy near reading; require every enabled channel clear for absence."""
        now = time.monotonic()
        present = any(value is not None and value <= self._presence_range_cm and diagnostics.get(name) == "valid"
                      for name, value in readings.items())
        clear = bool(readings) and all(
            (value is not None and diagnostics.get(name) == "valid")
            or (value is None and diagnostics.get(name) == "out_of_range")
            for name, value in readings.items()
        )
        with self._lock:
            stale = self._presence_sample_at is None or now - self._presence_sample_at > self._presence_sample_max_age_s
            if stale:
                self._presence_candidate_since = None
                self._absence_since = None
            self._presence_sample_at = now
            if present:
                if self._presence_candidate_since is None:
                    self._presence_candidate_since = now
                confirmed = now - self._presence_candidate_since >= self._presence_hold_s
                self._presence_state = "present" if confirmed else "detecting"
                if confirmed:
                    self._absence_since = None
                    self._last_engaged_at = now
                    if self._state in {"running", "verifying_stop"}:
                        self._sensor_near_samples += 1
            else:
                self._presence_candidate_since = None
                self._presence_state = "absent" if clear else "unknown"
                if not clear:
                    self._absence_since = None
            self._presence_message = "" if present or clear else "a sensor has no reliable reading"
            if self._state not in {"running", "verifying_stop"}:
                self._absence_since = None
            camera_engaged = self._camera_engaged_locked(now)
            if camera_engaged:
                self._absence_since = None
            if clear and not present and not camera_engaged and self._state in {"running", "verifying_stop"} and self._absence_since is None:
                self._absence_since = now

    def _abandon_reason_locked(self, now: float) -> str | None:
        extended = self._activity_config.get("continue_while_active", False)
        if not extended and now - self._started_monotonic >= self._safety_timeout_s:
            return "timeout"
        if (self._presence_timeout_s > 0 and self._presence_state == "absent" and self._absence_since is not None
                and self._presence_sample_at is not None
                and now - self._presence_sample_at <= self._presence_sample_max_age_s
                and now - self._absence_since >= self._presence_timeout_s and not self._camera_engaged_locked(now)):
            return "absence"
        if (extended and now - self._started_monotonic >= self._safety_timeout_s
                and (self._last_engaged_at is None or now - self._last_engaged_at >= self._presence_timeout_s)):
            return "timeout"
        return None

    def _check_timeouts(self) -> None:
        with self._lock:
            if self._pending_outcome is not None:
                self._save_outcome_locked()
                return
            if self._state not in {"running", "verifying_stop"} or self._started_monotonic is None:
                return
            now = time.monotonic()
            reason = self._abandon_reason_locked(now)
            if reason is not None:
                self._abandon_locked(now, reason)

    def _current_attempt_row(self, ended_at: datetime, ended_monotonic: float, reason: str) -> dict | None:
        with self._lock:
            if self._attempt_started_at is None or self._attempt_started_monotonic is None or not self._session_id:
                return None
            return {
                "session_id": self._session_id,
                "attempt_number": self._attempt_number,
                "attempt_start_ts": self._attempt_started_at.isoformat(timespec="seconds"),
                "attempt_end_ts": ended_at.isoformat(timespec="seconds"),
                "attempt_time_s": f"{max(0, ended_monotonic - self._attempt_started_monotonic):.1f}",
                "end_reason": reason,
                **self._distance_log_fields(self._attempt_start_distances),
                "notes": "group session attempt",
            }

    def on_handoff(self, distance_snapshot: dict | None = None) -> None:
        """Save the current attempt before passing the timer to the next player."""
        with self._lock:
            if self._state != "running":
                return
            ended_monotonic = time.monotonic()
            ended_at = self._started_at + timedelta(seconds=ended_monotonic - self._started_monotonic)
            row = self._current_attempt_row(ended_at, ended_monotonic, "handoff")
            try:
                self._journal.append_attempt(row)
            except Exception as exc:
                self._message = f"Could not save the handoff. Try again: {exc}"
                self._feedback_revision += 1
                return
            self._attempt_number += 1
            self._attempt_started_at = ended_at
            self._attempt_started_monotonic = ended_monotonic
            self._attempt_start_distances = distance_snapshot
            self._attempt_elapsed_s = None
            self._last_engaged_at = ended_monotonic
            self._absence_since = None
            self._message = f"Next player - attempt {self._attempt_number}. Group timer continues."
            self._feedback_revision += 1

    def _watch_timeout(self) -> None:
        while True:
            self._check_timeouts()
            self._approach_tracker.retry_events()
            self._journal.retry_exports()
            time.sleep(1.0)

    def _abandon_locked(self, now: float, reason: str) -> None:
        elapsed_s = now - self._started_monotonic
        if reason == "absence":
            elapsed_s = max(0, elapsed_s - self._presence_timeout_s)
            notes = (
                f"abandoned: no sensor presence or camera activity for {self._presence_timeout_s:g} s; "
                f"presence_range_cm={self._presence_range_cm:g}; "
                f"absence_buffer_excluded_s={self._presence_timeout_s:g}; "
                f"closed_ts={datetime.now().isoformat(timespec='seconds')}; completion not verified"
            )
            message = f"Nobody detected for {self._presence_timeout_s:g} s. Session saved as abandoned."
        else:
            notes = f"abandoned: safety timeout after {int(self._safety_timeout_s)} s; completion not verified"
            if self._activity_config.get("continue_while_active"):
                notes = f"abandoned: no recent engagement evidence beyond {self._safety_timeout_s:g} s benchmark"
            message = "Previous session timed out and was saved as abandoned. Press to start."
        self._queue_outcome_locked(elapsed_s, "abandoned", reason, None, notes, message)

    def _queue_outcome_locked(self, elapsed_s, outcome, source, verification, notes, message):
        stopped_at = self._started_at + timedelta(seconds=elapsed_s)
        attempt = self._current_attempt_row(
            stopped_at, self._started_monotonic + elapsed_s, "completed" if outcome == "yes" else source,
        )
        if self._activity_config:
            notes += "; camera_start_policy=white_piece_motion"
        if self._approach is not None:
            notes += f"; approach_sensors={','.join(self._approach['sensors'])}"
        row = {
            "session_id": self._session_id,
            "stop_ts": stopped_at.isoformat(timespec="seconds"),
            "solve_time_s": f"{elapsed_s:.1f}",
            "completed": outcome,
            **self._activity_fields(elapsed_s, source),
            "notes": notes,
        }
        self._state = "saving_complete" if outcome == "yes" else "saving_abandoned"
        self._elapsed_s = elapsed_s
        self._pending_outcome = row, attempt, stopped_at, verification, message
        self._save_outcome_locked()

    def _save_outcome_locked(self):
        row, attempt, stopped_at, verification, message = self._pending_outcome
        try:
            self._journal.finish(row, attempt)
        except Exception as exc:
            self._message = f"Could not save the outcome. Retrying: {exc}"
            return
        self._pending_outcome = None
        self._verification = verification
        self._stopped_at = stopped_at
        self._state = "complete" if row["completed"] == "yes" else "ready"
        if self._state == "ready":
            self._started_at = None
            self._started_monotonic = None
            self._approach = None
            self._attempt_started_at = None
            self._attempt_started_monotonic = None
            self._attempt_start_distances = None
        self._message = message
        self._feedback_revision += 1
        delay = "post_solve_auto_start_s" if row["completed"] == "yes" else "start_retry_s"
        self._auto_start_after = time.monotonic() + self._activity_config.get(delay, 3)
        self._auto_complete_since = None
        self._absence_since = None
        self._attempt_elapsed_s = None if attempt is None else float(attempt["attempt_time_s"])

    def on_switch_press(self, distance_snapshot: dict | None = None, *, source: str = "button",
                        start_only: bool = False, frame: bytes | None = None) -> None:
        """Handle a debounced press from the configured GPIO without blocking the callback."""
        now = datetime.now()
        jpeg = frame if frame is not None else self._camera.latest_jpeg(max_age_s=self._max_frame_age_s)[0]
        approach = self._approach_tracker.snapshot()
        with self._lock:
            if source == "button":
                self._last_engaged_at = time.monotonic()
                self._absence_since = None
            if self._state in {"ready", "complete"}:
                self._start_source = source
                self._camera_motion_frames = 0
                self._post_baseline_motion_frames = 0
                self._sensor_near_samples = 0
                self._auto_complete_since = None
                self._state = "validating_start"
                self._message = "Checking that the puzzle has been reset."
                self._verification = None
                self._session_id = None
                self._started_at = None
                self._started_monotonic = None
                self._stopped_at = None
                self._elapsed_s = None
                self._approach = None
                self._attempt_number = 0
                self._attempt_started_at = None
                self._attempt_started_monotonic = None
                self._attempt_start_distances = None
                self._attempt_elapsed_s = None
                threading.Thread(
                    target=self._validate_start,
                    args=(now, time.monotonic(), jpeg, approach, distance_snapshot),
                    name="session-start-check",
                    daemon=True,
                ).start()
                return
            if self._state != "running" or start_only:
                return
            session_id = self._session_id
            elapsed_s = time.monotonic() - self._started_monotonic
            self._state = "verifying_stop"
            self._elapsed_s = elapsed_s
            self._message = "Checking whether the T is complete."

        threading.Thread(
            target=self._verify_stop,
            args=(elapsed_s, jpeg, session_id),
            name="session-stop-check",
            daemon=True,
        ).start()

    def _check_frame(self, jpeg: bytes | None) -> dict:
        try:
            if jpeg is None:
                return {"state": "error", "message": "camera frame is not ready"}
            return self._verifier.check(jpeg)
        except Exception as exc:  # The next press must remain usable if vision has a transient fault.
            return {"state": "error", "message": f"verification failed: {exc}"}

    def _validate_start(
        self, started_at: datetime, started_monotonic: float, jpeg: bytes | None, approach: dict | None,
        distance_snapshot: dict | None,
    ) -> None:
        verification = self._check_frame(jpeg)
        if verification.get("state") == "incomplete" and not verification.get("candidates"):
            verification = {"state": "error", "message": "Waiting for a fully visible puzzle piece before starting."}
        reserved_session_id = None
        if verification["state"] == "incomplete":
            try:
                def persist_start(matched, approach_row):
                    nonlocal reserved_session_id
                    start_row = {
                        "start_ts": started_at.isoformat(timespec="seconds"),
                        "start_source": self._start_source,
                        **self._distance_log_fields(distance_snapshot),
                    }
                    if matched is not None:
                        start_row.update(
                            approach_ts=matched["approach_ts"],
                            approach_to_start_s=approach_row["approach_to_engagement_s"],
                            min_distance_cm=approach_row["min_distance_cm"],
                        )
                    reserved_session_id = self._journal.begin(start_row, approach_row)

                approach = self._approach_tracker.consume(
                    None if approach is None else approach["id"], started_at, started_monotonic,
                    distance_snapshot=distance_snapshot, engagement_source=self._start_source,
                    persist_start=persist_start,
                )
            except Exception as exc:
                verification = {"state": "error", "message": f"could not save the start: {exc}"}
        with self._lock:
            self._verification = verification
            if self._start_source == "button" or verification["state"] == "incomplete":
                self._feedback_revision += 1
            if verification["state"] == "incomplete":
                self._state = "running"
                self._message = "Timer running. Press again to check completion."
                self._started_at = started_at
                self._started_monotonic = started_monotonic
                self._absence_since = None
                self._session_id = reserved_session_id
                self._approach = approach
                self._attempt_number = 1
                self._attempt_started_at = started_at
                self._attempt_started_monotonic = started_monotonic
                self._attempt_start_distances = distance_snapshot
                self._attempt_elapsed_s = None
            elif verification["state"] == "complete":
                self._state = "ready"
                self._message = "Puzzle is already complete. Reset it before starting."
            else:
                self._state = "ready"
                self._message = verification.get("message", "Cannot verify the starting puzzle state.")

    def _verify_stop(
        self, elapsed_s: float, jpeg: bytes | None, session_id: str, source: str = "button",
        checked: dict | None = None,
    ) -> None:
        verification = self._check_frame(jpeg) if checked is None else checked
        with self._lock:
            if self._state != "verifying_stop" or self._session_id != session_id:
                return
            now = time.monotonic()
            abandon_reason = self._abandon_reason_locked(now)
            if abandon_reason is not None:
                self._abandon_locked(now, abandon_reason)
                return
            if verification["state"] != "complete":
                self._state = "running"
                self._elapsed_s = None
                self._verification = verification
                self._message = (
                    "Puzzle is incomplete - timer continues." if verification["state"] == "incomplete"
                    else verification.get("message", "Verification failed; try again.")
                )
                self._feedback_revision += 1
                return
            notes = (
                f"dashboard stopwatch; verification=complete; shape_score={verification['shape_score']}; "
                f"area_ratio={verification['area_ratio']}"
            )
            if source == "camera":
                notes += f"; completion_hold_s={self._activity_config.get('completion_hold_s', 3)}"
            self._queue_outcome_locked(elapsed_s, "yes", source, verification, notes, "Complete puzzle verified.")

    def status(self) -> dict:
        with self._lock:
            now = time.monotonic()
            active = self._state in {"running", "verifying_stop"}
            stale = self._presence_sample_at is None or now - self._presence_sample_at > self._presence_sample_max_age_s
            absent_s = 0 if self._absence_since is None or stale else max(0, now - self._absence_since)
            elapsed_s = self._elapsed_s
            attempt_elapsed_s = self._attempt_elapsed_s
            if self._state in {"running", "verifying_stop"}:
                elapsed_s = time.monotonic() - self._started_monotonic
            if self._attempt_started_monotonic is not None and self._state in {"running", "verifying_stop"}:
                attempt_elapsed_s = max(0, time.monotonic() - self._attempt_started_monotonic)
            return {
                "state": self._state,
                "message": self._message,
                "feedback_revision": self._feedback_revision,
                "elapsed_s": elapsed_s,
                "started_at": None if self._started_at is None else self._started_at.isoformat(timespec="seconds"),
                "stopped_at": None if self._stopped_at is None else self._stopped_at.isoformat(timespec="seconds"),
                "verification": self._verification,
                "session_id": self._session_id,
                "attempt_number": self._attempt_number,
                "attempt_elapsed_s": attempt_elapsed_s,
                "start_source": self._start_source,
                "baseline_s": self._safety_timeout_s,
                "baseline_exceeded": elapsed_s is not None and elapsed_s >= self._safety_timeout_s,
                "continue_while_active": self._activity_config.get("continue_while_active", False),
                "camera_motion_frames": self._camera_motion_frames,
                "csv_export_error": self._journal.export_error,
                "presence": {
                    "active": active,
                    "state": "unknown" if stale else self._presence_state,
                    "message": "waiting for fresh sensor readings" if stale else self._presence_message,
                    "range_cm": self._presence_range_cm,
                    "timeout_s": self._presence_timeout_s,
                    "absent_s": absent_s,
                    "remaining_s": max(0, self._presence_timeout_s - absent_s),
                    "camera_active": self._camera_engaged_locked(now),
                },
            }


def make_handler(monitor: HardwareMonitor, camera: CameraStream, verifier: CompletionVerifier,
                 stopwatch: StopwatchSession, calibration_logger: SensorCalibrationLogger, display=None,
                 data_dir="data", timeout_s=600, activity=None, max_frame_age_s=2):
    class DashboardHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            path = urlparse(self.path).path
            if path == "/":
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", PAGE.encode())
            elif path == "/api/status":
                status = monitor.status()
                status["camera"] = camera.status()
                status["verification"] = verifier.status()
                status["session"] = stopwatch.status()
                status["camera_activity"] = activity.status() if activity else {"state": "disabled"}
                status["display"] = display.status() if display else {"state": "disabled"}
                payload = json.dumps(status).encode()
                self._send_bytes(HTTPStatus.OK, "application/json", payload)
            elif path == "/api/funnel":
                try:
                    self._send_json(HTTPStatus.OK, summarize_funnel(data_dir, timeout_s))
                except (OSError, ValueError, sqlite3.Error) as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"message": str(exc)})
            elif path == "/stream.mjpg":
                self._stream_mjpeg()
            elif path == "/frame.jpg":
                jpeg, _ = camera.latest_jpeg(max_age_s=max_frame_age_s)
                if jpeg is None:
                    self._send_bytes(HTTPStatus.SERVICE_UNAVAILABLE, "text/plain; charset=utf-8", b"camera frame is not ready")
                else:
                    self._send_bytes(HTTPStatus.OK, "image/jpeg", jpeg)
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/api/calibration/capture":
                position = parse_qs(parsed.query).get("position", [""])[0].lower()
                try:
                    result = monitor.capture_calibration(position, calibration_logger)
                except (OSError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"message": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return
            jpeg, _ = camera.latest_jpeg(max_age_s=max_frame_age_s)
            if jpeg is None:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"message": "camera frame is not ready"})
                return
            try:
                if path == "/api/reference/capture":
                    result = verifier.capture_reference(jpeg)
                elif path == "/api/reference/check":
                    result = verifier.check(jpeg)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
            except (OSError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"message": str(exc)})
                return
            self._send_json(HTTPStatus.OK, result)

        def _send_bytes(self, status: HTTPStatus, content_type: str, payload: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, status: HTTPStatus, payload: dict) -> None:
            self._send_bytes(status, "application/json", json.dumps(payload).encode())

        def _stream_mjpeg(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last_sequence = -1
            try:
                while True:
                    jpeg, sequence = camera.latest_jpeg(max_age_s=max_frame_age_s)
                    if jpeg is None or sequence == last_sequence:
                        time.sleep(0.05)
                        continue
                    last_sequence = sequence
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                    self.wfile.write(jpeg)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args) -> None:
            return

    return DashboardHandler


def main() -> None:
    config = load_config()
    parser = argparse.ArgumentParser(description="Serve the local puzzle-rig webcam and hardware dashboard.")
    parser.add_argument("--host", default=config["dashboard"]["host"])
    parser.add_argument("--port", type=int, default=config["dashboard"]["port"])
    args = parser.parse_args()

    verifier = CompletionVerifier(config["completion"])
    camera_config = config["camera"]
    camera = CameraStream(
        camera_config["index"], camera_config["width"], camera_config["height"],
        camera_config["fps"], config["dashboard"]["jpeg_quality"],
    )
    journal = SessionJournal(config["data"]["dir"], config["data"]["csv"])
    journal.recover_interrupted()
    calibration_logger = SensorCalibrationLogger(config["data"]["dir"])
    approach_tracker = ApproachTracker(config["session"], journal)
    stopwatch = StopwatchSession(
        camera, verifier, journal, approach_tracker,
        config["session"]["safety_timeout_s"],
        presence_timeout_s=config["session"].get("presence_timeout_s", 0),
        presence_range_cm=config["session"]["approach_cm"],
        presence_sample_max_age_s=config["session"].get("presence_sample_max_age_s", 3),
        presence_hold_s=config["session"]["approach_hold_s"],
        camera_activity_config=config.get("camera_activity"),
    )
    display_settings = config.get('display', {})
    if display_settings.get('enabled'):
        display_type = display_settings.get('type', 'tm1637').lower()
        if display_type == 'tm1637':
            display_pins = [display_settings['clk'], display_settings['dio']]
            if len(set(display_pins)) != 2 or set(display_pins) & set(config['pins'].values()):
                raise ValueError('Display pins overlap each other or an existing sensor/switch')
        elif display_type != 'sh1106':
            raise ValueError(f'Unsupported display type: {display_type}')
    display = SessionDisplay(display_settings, stopwatch.status, config['session']['result_hold_s'])
    monitor = HardwareMonitor(
        config, approach_tracker,
        on_switch_press=stopwatch.on_switch_press,
        on_handoff=stopwatch.on_handoff,
        session_active=stopwatch.is_active,
        can_handoff=stopwatch.can_handoff,
        on_presence_sample=stopwatch.on_presence_sample,
    )
    activity = CameraActivityMonitor(
        config["camera_activity"], camera,
        lambda sample, jpeg: stopwatch.on_camera_activity(sample, jpeg, monitor.distance_snapshot),
        config["completion"],
    )
    try:
        camera.start()
        monitor.start()
        display.start()
        activity.start()
        server = ThreadingHTTPServer(
            (args.host, args.port),
            make_handler(monitor, camera, verifier, stopwatch, calibration_logger, display,
                         config["data"]["dir"], config["session"]["safety_timeout_s"], activity,
                         max_frame_age_s=config["camera_activity"]["max_frame_age_s"]),
        )
        print(f"Dashboard running at http://{args.host}:{args.port}")
        if args.host in {"127.0.0.1", "localhost"}:
            print("Remote access: use an SSH tunnel to this local port.")
        print("Press Ctrl+C to stop. Webcam frames stay in memory and are not recorded.")
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping dashboard.")
    finally:
        if "server" in locals():
            server.server_close()
        activity.stop()
        camera.stop()
        display.stop()
        monitor.stop()


if __name__ == "__main__":
    main()
