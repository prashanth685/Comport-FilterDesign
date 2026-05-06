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
            print(f"✓ Connected {self.port}")

            buffer = ""

            while self.running:
                if ser.in_waiting:
                    raw = ser.read(ser.in_waiting)
                    data = raw.decode(errors="ignore")
                    buffer += data

                    # Extract packets between # and $
                    matches = re.findall(r'#([\d\-\.\,]+)\$', buffer)

                    for match in matches:
                        values = match.split(',')
                        for v in values:
                            try:
                                self.q.put(float(v.strip()))
                            except:
                                pass

                    # Clean processed buffer
                    if matches:
                        last = buffer.rfind('$')
                        buffer = buffer[last+1:]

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

        self.setWindowTitle("1024 Sample Plotter with Voltage Conversion (0-511, 512-1023, Gain)")
        self.setGeometry(200, 200, 1400, 900)

        # ---- CONFIG ---- #
        self.window_size = 1024  # Total samples needed
        self.half_size = 512     # Half of the window
        self.packet_buffer = []  # Buffer to collect all samples
        self.total_values_received = 0
        
        # ADC to Voltage conversion factor
        self.adc_max = 4096  # 10-bit ADC (0-1023)
        self.v_ref = 3.3     # Reference voltage 3.3V
        self.conversion_factor = self.v_ref / self.adc_max  # 3.3/1024

        self.q = queue.Queue()
        self.thread = None

        # ---- UI ---- #
        layout = QVBoxLayout()

        # Control panel
        top = QHBoxLayout()

        self.port_box = QComboBox()
        top.addWidget(self.port_box)

        self.refresh_btn = QPushButton("Refresh")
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

        self.clear_btn = QPushButton("Clear")
        top.addWidget(self.clear_btn)

        self.stats_label = QLabel("Waiting for data...")
        top.addWidget(self.stats_label)

        layout.addLayout(top)

        # ---- PLOT 1 (First half: 0-511) with voltage conversion ---- #
        self.plot1 = pg.PlotWidget()
        self.plot1.setBackground("w")
        self.plot1.setTitle("Plot 1: Samples 0-511 (First Half) - Voltage (V)")
        self.plot1.setLabel("left", "Voltage (V)")
        self.plot1.setLabel("bottom", "Sample Index")
        self.plot1.showGrid(x=True, y=True)
        self.curve1 = self.plot1.plot(pen='b')
        layout.addWidget(self.plot1)

        # ---- PLOT 2 (Second half: 512-1023) with voltage conversion ---- #
        self.plot2 = pg.PlotWidget()
        self.plot2.setBackground("w")
        self.plot2.setTitle("Plot 2: Samples 512-1023 (Second Half) - Voltage (V)")
        self.plot2.setLabel("left", "Voltage (V)")
        self.plot2.setLabel("bottom", "Sample Index")
        self.plot2.showGrid(x=True, y=True)
        self.curve2 = self.plot2.plot(pen='r')
        layout.addWidget(self.plot2)

        # ---- PLOT 3 (Gain: second half / first half) ---- #
        self.plot3 = pg.PlotWidget()
        self.plot3.setBackground("w")
        self.plot3.setTitle("Plot 3: Gain (Samples 512-1023 / Samples 0-511)")
        self.plot3.setLabel("left", "Gain")
        self.plot3.setLabel("bottom", "Sample Index")
        self.plot3.showGrid(x=True, y=True)
        self.curve3 = self.plot3.plot(pen='g')
        layout.addWidget(self.plot3)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        # ---- EVENTS ---- #
        self.refresh_btn.clicked.connect(self.scan_ports)
        self.connect_btn.clicked.connect(self.connect_serial)
        self.disconnect_btn.clicked.connect(self.disconnect_serial)
        self.clear_btn.clicked.connect(self.clear_plot)

        self.scan_ports()

        # Timer
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_plot)
        self.timer.start(30)

    # ---------------- PORT SCAN ---------------- #
    def scan_ports(self):
        self.port_box.clear()
        ports = list_ports.comports()
        for p in ports:
            self.port_box.addItem(p.device)

    # ---------------- CONNECT ---------------- #
    def connect_serial(self):
        port = self.port_box.currentText()
        baud = int(self.baud_box.currentText())

        self.q = queue.Queue()
        self.packet_buffer = []

        self.thread = SerialThread(port, baud, self.q)
        self.thread.start()

        self.connect_btn.setEnabled(False)
        self.disconnect_btn.setEnabled(True)

    # ---------------- DISCONNECT ---------------- #
    def disconnect_serial(self):
        if self.thread:
            self.thread.stop()
            self.thread = None

        self.connect_btn.setEnabled(True)
        self.disconnect_btn.setEnabled(False)

    # ---------------- CLEAR ---------------- #
    def clear_plot(self):
        self.packet_buffer = []
        self.total_values_received = 0
        self.curve1.setData([], [])
        self.curve2.setData([], [])
        self.curve3.setData([], [])
        self.stats_label.setText("Cleared")

    # ---------------- UPDATE PLOT ---------------- #
    def update_plot(self):
        # Collect data
        while not self.q.empty():
            try:
                val = self.q.get_nowait()
                self.packet_buffer.append(val)
                self.total_values_received += 1
            except:
                break

        # When we have 1024 samples
        if len(self.packet_buffer) >= self.window_size:
            # Split into two halves (raw ADC values)
            first_half_raw = np.array(self.packet_buffer[:self.half_size])      # Samples 0-511
            second_half_raw = np.array(self.packet_buffer[self.half_size:self.window_size])  # Samples 512-1023
            
            # Convert ADC values to voltage: V = (ADC_value * 3.3) / 1024
            first_half_voltage = first_half_raw * self.conversion_factor
            second_half_voltage = second_half_raw * self.conversion_factor
            
            # X axes (fixed ranges)
            x_first = np.arange(self.half_size)        # 0 to 511
            x_second = np.arange(self.half_size, self.window_size)  # 512 to 1023
            
            # Calculate gain using raw ADC values (or voltage - both give same ratio)
            epsilon = 1e-10
            gain = second_half_raw / first_half_raw + epsilon
            
            # Create full gain array for plotting over 1024 samples
            gain_full = np.zeros(self.window_size)
            gain_full[self.half_size:] = gain  # Place gain at indices 512-1023
            
            # X-axis for gain (full range)
            x_gain = np.arange(self.window_size)  # 0 to 1023
            
            # Plot all three
            self.curve1.setData(x_first, first_half_voltage)
            self.curve2.setData(x_second, second_half_voltage)
            self.curve3.setData(x_gain, gain_full)
            
            # Set fixed X ranges
            self.plot1.setXRange(0, self.half_size - 1)  # Fixed 0-511
            self.plot2.setXRange(self.half_size, self.window_size - 1)  # Fixed 512-1023
            self.plot3.setXRange(0, self.window_size - 1)  # Fixed 0-1023
            
            # Enable auto range for Y axis only
            self.plot1.enableAutoRange(axis='y')
            self.plot2.enableAutoRange(axis='y')
            self.plot3.enableAutoRange(axis='y')
            
            # Calculate statistics for display
            gain_no_nan = gain[~np.isnan(gain)]
            if len(gain_no_nan) > 0:
                gain_min = np.min(gain_no_nan)
                gain_max = np.max(gain_no_nan)
            else:
                gain_min = gain_max = 0
            
            # Update statistics
            self.stats_label.setText(
                f"Plotted 1024 samples | "
                f"Ch1 Voltage: [{np.min(first_half_voltage):.3f}, {np.max(first_half_voltage):.3f}]V | "
                f"Ch2 Voltage: [{np.min(second_half_voltage):.3f}, {np.max(second_half_voltage):.3f}]V | "
                f"Gain: [{gain_min:.3f}, {gain_max:.3f}]"
            )
            
            print(f"\n✅ New 1024-sample window plotted")
            print(f"   ADC to Voltage conversion: {self.v_ref}V / {self.adc_max} = {self.conversion_factor:.6f}V/step")
            print(f"   Samples 0-511   Voltage range: [{np.min(first_half_voltage):.4f}, {np.max(first_half_voltage):.4f}] V")
            print(f"   Samples 512-1023 Voltage range: [{np.min(second_half_voltage):.4f}, {np.max(second_half_voltage):.4f}] V")
            print(f"   Gain range: [{gain_min:.4f}, {gain_max:.4f}]")
            
            # Clear buffer after plotting
            self.packet_buffer = []


# ---------------- RUN ---------------- #
if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec_())