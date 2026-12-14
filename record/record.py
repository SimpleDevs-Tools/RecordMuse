import csv
import time
import os
import argparse
from datetime import datetime
import signal
from queue import Queue, Empty
from threading import Thread, Event, Lock
from collections import deque

import numpy as np
from pylsl import StreamInlet, resolve_byprop

import pyqtgraph as pg
from pyqtgraph.Qt import QtCore, QtWidgets

import stream_info
from phone import paired_record

# ===================== ARGUMENTS =====================

parser = argparse.ArgumentParser(description="Record LSL streams of Muse devices. You can provide an output directory if needed.")
parser.add_argument('-c', '--config', help="Path to a preset configuration `.yaml` file that is used to identify which streams to record. Default='record/stream_presets.yaml'.", type=str, default="record/stream_presets.yaml")
parser.add_argument('-d', '--dir', help='Provide an output directory where all files are to be saved.', type=str, default=None)
parser.add_argument('-rd', '--record_duration', help="If toggled, you can define for how long the recording runs for, in seconds.", type=float)
parser.add_argument('-v', '--visualize', help="Enable live visualization (PyQtGraph windows). Disabling visualizations may help with improving performance.", action="store_true")
parser.add_argument("--phone", help="Optional Phone IMU IP address")
args = parser.parse_args()

# ===================== CONFIG =====================

_STREAM_PRESET, _STREAMS, _ = stream_info.get_best_stream_preset(presets_src=args.config)
print("Optimal stream preset:", _STREAM_PRESET)
_STREAM_TYPES = [s['type'] for s in _STREAMS]
_STREAM_CHANNELS = {s['type']:s['channels'] for s in _STREAMS}
_STREAM_RATES = {s['type']:s['sample_rate'] for s in _STREAMS}

VIS_WINDOW_SEC = 5
PLOT_FPS = 20

# ===================== GLOBALS =====================

stop_event = Event()

base_outdir = args.dir if args.dir is not None else datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
outdir = "_recording_" + base_outdir
count = 0
while os.path.exists(outdir):
    count += 1
    outdir = f"{base_outdir}_{count}"
os.makedirs(outdir, exist_ok=True)

queues = {stype: Queue() for stype in _STREAM_TYPES}

viz_buffers = {}
viz_locks = {}

if args.visualize:
    for stype in _STREAM_TYPES:
        maxlen = VIS_WINDOW_SEC * _STREAM_RATES[stype]
        viz_buffers[stype] = deque(maxlen=maxlen)
        viz_locks[stype] = Lock()


# ===================== PRODUCER =====================

def producer_thread(stream_type):
    print(f"Searching for {stream_type} stream...")
    streams = resolve_byprop('type', stream_type, timeout=10.0)

    if not streams:
        print(f"ERROR: {stream_type} stream not found.")
        return

    inlet = StreamInlet(streams[0])
    print(f"Streaming {stream_type}")

    while not stop_event.is_set():
        sample, lsl_ts = inlet.pull_sample(timeout=1.0)
        if sample is None:
            continue

        unix_ms = lsl_ts * 1000
        row = [unix_ms, lsl_ts] + sample

        queues[stream_type].put(row)

        # Non-blocking visualization tap
        if args.visualize:
            with viz_locks[stream_type]:
                viz_buffers[stream_type].append(sample)


# ===================== CONSUMER =====================

def consumer_thread(stream_type):
    filepath = os.path.join(outdir, f"{stream_type}.csv")

    with open(filepath, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['unix_ms', 'lsl_unix_ts', *_STREAM_CHANNELS[stream_type]])

        while not stop_event.is_set() or not queues[stream_type].empty():
            try:
                row = queues[stream_type].get(timeout=0.5)
                writer.writerow(row)
                queues[stream_type].task_done()
            except Empty:
                continue


# ===================== VISUALIZATION =====================

class StreamWindow(QtWidgets.QWidget):
    def __init__(self, stream_type):
        super().__init__()
        self.stream_type = stream_type
        self.channels = _STREAM_CHANNELS[stream_type]
        self.n_ch = len(self.channels)

        self.setWindowTitle(stream_type)
        self.resize(800, 400)

        layout = QtWidgets.QVBoxLayout(self)

        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True)
        self.plot.addLegend()
        layout.addWidget(self.plot)

        self.curves = []
        for i, ch in enumerate(self.channels):
            curve = self.plot.plot(
                pen=pg.intColor(i),
                name=ch
            )
            self.curves.append(curve)

        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.update_plot)
        self.timer.start(int(1000 / PLOT_FPS))

    def update_plot(self):
        with viz_locks[self.stream_type]:
            data = np.array(viz_buffers[self.stream_type])

        if data.size == 0:
            return

        x = np.arange(len(data))

        for ch in range(self.n_ch):
            self.curves[ch].setData(x, data[:, ch])

class EEGWindow(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()

        self.stream_type = 'EEG'
        self.channels = _STREAM_CHANNELS['EEG']
        self.n_ch = len(self.channels)

        self.setWindowTitle("EEG")
        self.resize(900, 600)

        layout = QtWidgets.QVBoxLayout(self)

        self.graphics = pg.GraphicsLayoutWidget()
        layout.addWidget(self.graphics)

        self.plots = []
        self.curves = []

        for i, ch in enumerate(self.channels):
            p = self.graphics.addPlot(row=i, col=0)
            p.showGrid(x=True, y=True)
            p.setLabel('left', ch)

            if i > 0:
                p.setXLink(self.plots[0])

            curve = p.plot(pen='c')
            self.plots.append(p)
            self.curves.append(curve)

        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self.update_plot)
        self.timer.start(int(1000 / PLOT_FPS))

    def update_plot(self):
        with viz_locks['EEG']:
            data = np.array(viz_buffers['EEG'])

        if data.size == 0:
            return

        x = np.arange(len(data))

        for ch in range(self.n_ch):
            self.curves[ch].setData(x, data[:, ch])


# ===================== CLOSING =====================

def handle_sigint(sig, frame):
    print("\nCtrl+C detected — stopping recording...")
    stop_event.set()
    QtWidgets.QApplication.quit()

def timed_stop(seconds):
    print(f"Recording will stop automatically after {seconds} seconds.")
    time.sleep(seconds)
    print("\nTimer expired — stopping recording...")
    stop_event.set()

def check_shutdown():
    if stop_event.is_set():
        print("Qt Shutdown initiated")
        QtWidgets.QApplication.quit()

# ===================== MAIN =====================

def record():
    threads = []

    # Start recording threads
    for stype in _STREAM_TYPES:
        p = Thread(target=producer_thread, args=(stype,), daemon=True)
        c = Thread(target=consumer_thread, args=(stype,), daemon=True)
        p.start()
        c.start()
        threads.extend([p, c])

    print(f"Recording into folder: {outdir}")

    app = None
    if args.visualize:
        app = QtWidgets.QApplication([])

    if args.visualize:
        signal.signal(signal.SIGINT, handle_sigint)

        sig_timer = QtCore.QTimer()
        sig_timer.start(100)
        sig_timer.timeout.connect(lambda: None)

        shutdown_timer = QtCore.QTimer()
        shutdown_timer.start(100)
        shutdown_timer.timeout.connect(check_shutdown)
    # --- Enable Ctrl+C handling ---
    signal.signal(signal.SIGINT, handle_sigint)

    # Allow Python to process signals while Qt runs
    sig_timer = QtCore.QTimer()
    sig_timer.start(100)
    sig_timer.timeout.connect(lambda: None)

    # QT-side stop check
    shutdown_timer = QtCore.QTimer()
    shutdown_timer.start(100)
    shutdown_timer.timeout.connect(check_shutdown)

    # Start timer thread if requested
    if args.record_duration is not None:
        timer_thread = Thread(
            target=timed_stop,
            args=(args.record_duration,),
            daemon=True
        )
        timer_thread.start()

    windows = []

    if args.visualize:
        windows.append(EEGWindow())
        windows[-1].show()

        for stype in [s for s in _STREAM_TYPES if s.lower() != 'eeg']:
            w = StreamWindow(stype)
            w.show()
            windows.append(w)

    try:
        if args.visualize:
            app.exec()
        else:
            # Headless mode: wait until stop_event is set
            while not stop_event.is_set():
                time.sleep(0.1)
    finally:
        print("\nStopping all streams...")
        stop_event.set()
        for t in threads:
            t.join(timeout=2)
        print("Recording session complete.")


# ===================== OPERATION =====================

if __name__ == "__main__":
    paired_record(record, args.phone, outdir)
