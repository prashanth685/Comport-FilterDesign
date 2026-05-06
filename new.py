import sys
import re
import time
import serial
import threading
import queue
import numpy as np

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget,
    QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QComboBox
)
from PyQt5.QtCore import QTimer

import pyqtgraph as pg
from serial.tools import list_ports


# ---------------- SERIAL THREAD ---------------- #
class SerialThread(threading.Thread):
    def __init__(self, port, baud, data_queue):
        super().__init__()
        self.port = port
        self.baud = baud
        self.q = data_queue
        self.running = False
        self.daemon = True

    def run(self):
        try:
            ser = serial.Serial(self.port, self.baud, timeout=0.1)
            self.running = True
            print(f"✓ Connected to {self.port}")

            buffer = ""
            while self.running:
                if ser.in_waiting:
                    raw = ser.read(ser.in_waiting)
                    data = raw.decode(errors="ignore")
                    buffer += data

                    matches = re.findall(r'#([\d\-\.\,]+)\$', buffer)
                    for match in matches:
                        values = match.split(',')
                        for v in values:
                            try:
                                self.q.put(float(v.strip()))
                            except:
                                pass

                    if matches:
                        last = buffer.rfind('$')
                        buffer = buffer[last + 1:]

                time.sleep(0.001)

            ser.close()
        except Exception as e:
            print("Serial Error:", e)

    def stop(self):
        self.running = False


# ---------------- MAIN WINDOW ---------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("VRMS and Gain vs Frequency Analyzer")
        self.setGeometry(100, 100, 1400, 900)

        # Configuration
        self.window_size = 1024
        self.half_size = 512
        self.plot2_start = 550

        self.packet_buffer = []
        
        # ADC to Voltage
        self.conversion_factor = 3.3 / 1024

        # Data for Plot 3 (Gain vs Frequency)
        self.frequency_points = []
        self.gain_db_points = []

        self.current_vrms_ch1 = 0.0
        self.current_vrms_ch2 = 0.0
        self.current_gain_db = 0.0
        self.current_frequency = 0.0

        self.q = queue.Queue()
        self.thread = None

        # ---------------- UI ---------------- #
        layout = QVBoxLayout()
        top = QHBoxLayout()

        self.port_box = QComboBox()
        top.addWidget(self.port_box)

        self.refresh_btn = QPushButton("Refresh Ports")
        top.addWidget(self.refresh_btn)

        self.baud_box = QComboBox()
        self.baud_box.addItems(["9600", "115200", "230400"])
        self.baud_box.setCurrentText("115200")
        top.addWidget(self.baud_box)

        self.connect_btn = QPushButton("Connect")
        top.addWidget(self.connect_btn)

        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.setEnabled(False)
        top.addWidget(self.disconnect_btn)

        self.clear_btn = QPushButton("Clear Waveform Plots")
        top.addWidget(self.clear_btn)

        self.clear_all_btn = QPushButton("Clear All Data")
        top.addWidget(self.clear_all_btn)

        self.stats_label = QLabel("Waiting for data...")
        top.addWidget(self.stats_label)

        layout.addLayout(top)

        # Plot 1: Channel 1 (Input)
        self.plot1 = pg.PlotWidget()
        self.plot1.setBackground("w")
        self.plot1.setTitle("Channel 1 - Input Signal (Samples 0-511)")
        self.plot1.setLabel("left", "Voltage (V)")
        self.plot1.setLabel("bottom", "Sample")
        self.plot1.showGrid(x=True, y=True)
        self.curve1 = self.plot1.plot(pen='b')
        layout.addWidget(self.plot1)

        # Plot 2: Channel 2 (Output)
        self.plot2 = pg.PlotWidget()
        self.plot2.setBackground("w")
        self.plot2.setTitle("Channel 2 - Output Signal (Samples 550-1023)")
        self.plot2.setLabel("left", "Voltage (V)")
        self.plot2.setLabel("bottom", "Sample")
        self.plot2.showGrid(x=True, y=True)
        self.curve2 = self.plot2.plot(pen='r')
        layout.addWidget(self.plot2)

        # Plot 3: Gain vs Frequency (Auto Updating)
        self.plot3 = pg.PlotWidget()
        self.plot3.setBackground("w")
        self.plot3.setTitle("Gain vs Frequency (Auto Updated)")
        self.plot3.setLabel("left", "Gain (dB)")
        self.plot3.setLabel("bottom", "Frequency (Hz)")
        self.plot3.showGrid(x=True, y=True)
        self.curve3 = self.plot3.plot(pen='g', symbol='o', symbolSize=7, symbolBrush=(0, 255, 0))
        layout.addWidget(self.plot3)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        # ---------------- Connections ---------------- #
        self.refresh_btn.clicked.connect(self.scan_ports)
        self.connect_btn.clicked.connect(self.connect_serial)
        self.disconnect_btn.clicked.connect(self.disconnect_serial)
        self.clear_btn.clicked.connect(self.clear_waveform_plots)
        self.clear_all_btn.clicked.connect(self.clear_all_data)

        self.scan_ports()

        # Timer for updating plots
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_plot)
        self.timer.start(30)

    # ---------------- FREQUENCY ESTIMATION ---------------- #
    def estimate_frequency(self, signal, fs=10000.0):
        """Estimate dominant frequency from Channel 1 using FFT"""
        if len(signal) < 64:
            return 0.0

        signal = signal - np.mean(signal)  # Remove DC
        N = len(signal)
        fft_vals = np.fft.rfft(signal)
        freqs = np.fft.rfftfreq(N, 1/fs)

        magnitude = np.abs(fft_vals)[1:]
        peak_idx = np.argmax(magnitude) + 1
        freq = freqs[peak_idx]

        return freq if 10 < freq < 50000 else 0.0

    # ---------------- PORT SCAN ---------------- #
    def scan_ports(self):
        self.port_box.clear()
        for p in list_ports.comports():
            self.port_box.addItem(p.device)

    def connect_serial(self):
        port = self.port_box.currentText()
        baud = int(self.baud_box.currentText())

        self.q = queue.Queue()
        self.packet_buffer = []

        self.thread = SerialThread(port, baud, self.q)
        self.thread.start()

        self.connect_btn.setEnabled(False)
        self.disconnect_btn.setEnabled(True)
        self.stats_label.setText("Connected - Receiving data...")

    def disconnect_serial(self):
        if self.thread:
            self.thread.stop()
            self.thread = None
        self.connect_btn.setEnabled(True)
        self.disconnect_btn.setEnabled(False)

    def clear_waveform_plots(self):
        self.packet_buffer = []
        self.curve1.setData([], [])
        self.curve2.setData([], [])
        self.stats_label.setText("Waveform plots cleared")

    def clear_all_data(self):
        self.frequency_points.clear()
        self.gain_db_points.clear()
        self.packet_buffer = []
        self.curve1.setData([], [])
        self.curve2.setData([], [])
        self.update_gain_plot()
        self.stats_label.setText("All data cleared")

    # ---------------- UPDATE GAIN PLOT ---------------- #
    def update_gain_plot(self):
        self.plot3.clear()
        if len(self.frequency_points) > 0:
            self.curve3 = self.plot3.plot(
                self.frequency_points, 
                self.gain_db_points,
                pen=pg.mkPen('g', width=2),
                symbol='o',
                symbolSize=7,
                symbolBrush=(0, 255, 0)
            )
            self.plot3.autoRange()

    # ---------------- MAIN UPDATE LOOP ---------------- #
    def update_plot(self):
        # Collect data from queue
        while not self.q.empty():
            try:
                val = self.q.get_nowait()
                self.packet_buffer.append(val)
            except:
                break

        if len(self.packet_buffer) >= self.window_size:
            data = np.array(self.packet_buffer[:self.window_size])

            # Split channels
            ch1_raw = data[:self.half_size]                    # Input (Ch1)
            ch2_raw = data[self.plot2_start:self.window_size]  # Output (Ch2)

            # Convert to voltage
            ch1_v = ch1_raw * self.conversion_factor
            ch2_v = ch2_raw * self.conversion_factor

            # Calculate VRMS (Peak-to-Peak)
            self.current_vrms_ch1 = np.max(ch1_v) - np.min(ch1_v)
            self.current_vrms_ch2 = np.max(ch2_v) - np.min(ch2_v)

            # Calculate Gain in dB
            if self.current_vrms_ch1 > 0.01:
                self.current_gain_db = 20 * np.log10(self.current_vrms_ch2 / self.current_vrms_ch1)
            else:
                self.current_gain_db = 0.0

            # Estimate Frequency from Channel 1
            self.current_frequency = self.estimate_frequency(ch1_v, fs=10000.0)  # Change fs if needed

            # === AUTO ADD POINT TO SWEEP PLOT ===
            if self.current_frequency > 10:   # Only add if valid frequency detected
                self.frequency_points.append(self.current_frequency)
                self.gain_db_points.append(self.current_gain_db)
                self.update_gain_plot()

            # Plot waveforms
            x1 = np.arange(self.half_size)
            x2 = np.arange(self.plot2_start, self.window_size)

            self.curve1.setData(x1, ch1_v)
            self.curve2.setData(x2, ch2_v)

            self.plot1.setXRange(0, self.half_size - 1)
            self.plot2.setXRange(self.plot2_start, self.window_size - 1)
            self.plot1.enableAutoRange(axis='y')
            self.plot2.enableAutoRange(axis='y')

            # Update Status
            self.stats_label.setText(
                f"Freq: {self.current_frequency:.1f} Hz | "
                f"VRMS Ch1: {self.current_vrms_ch1:.4f} V | "
                f"VRMS Ch2: {self.current_vrms_ch2:.4f} V | "
                f"Gain: {self.current_gain_db:.2f} dB | "
                f"Points: {len(self.frequency_points)}"
            )

            # Keep only latest data (sliding buffer)
            self.packet_buffer = self.packet_buffer[self.window_size:]


# ---------------- RUN ---------------- #
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())