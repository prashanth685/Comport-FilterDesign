import sys
import re
import time
import serial
import threading
import queue
import numpy as np
import pandas as pd
from datetime import datetime

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget,
    QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QComboBox, QFileDialog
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

        self.setWindowTitle("VRMS and Gain Analyzer")
        self.setGeometry(100, 100, 1450, 920)

        # Configuration
        self.window_size = 1025
        self.ch1_start = 1
        self.ch1_end = 512
        self.ch2_start = 551
        self.ch2_end = 1024
        self.freq_index = 1025
        
        self.ch1_start_0 = self.ch1_start - 1
        self.ch1_end_0 = self.ch1_end
        self.ch2_start_0 = self.ch2_start - 1
        self.ch2_end_0 = self.ch2_end
        self.freq_index_0 = self.freq_index - 1

        self.packet_buffer = []
        self.raw_packets = []          # ← NEW: Store raw ADC values
        self.conversion_factor = 3.3 / 4096 

        # History for Gain vs Frequency
        self.freq_history = []
        self.gain_history = []
        self.max_points = 300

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

        self.clear_btn = QPushButton("Clear Waveforms")
        top.addWidget(self.clear_btn)

        self.clear_all_btn = QPushButton("Clear All Data")
        top.addWidget(self.clear_all_btn)

        self.download_btn = QPushButton("Download Raw Data (CSV/Excel)")
        self.download_btn.clicked.connect(self.download_raw_csv)
        top.addWidget(self.download_btn)

        self.stats_label = QLabel("Waiting for data...")
        top.addWidget(self.stats_label)

        layout.addLayout(top)

        # Plot 1: Channel 1
        self.plot1 = pg.PlotWidget()
        self.plot1.setBackground("w")
        self.plot1.setLabel("left", "Voltage (V)")
        self.plot1.setLabel("bottom", "Sample Number")
        self.plot1.showGrid(x=True, y=True)
        self.curve1 = self.plot1.plot(pen='b')
        layout.addWidget(self.plot1)

        # Plot 2: Channel 2
        self.plot2 = pg.PlotWidget()
        self.plot2.setBackground("w")
        self.plot2.setLabel("left", "Voltage (V)")
        self.plot2.setLabel("bottom", "Sample Number")
        self.plot2.showGrid(x=True, y=True)
        self.curve2 = self.plot2.plot(pen='r')
        layout.addWidget(self.plot2)

        # Plot 3: Gain vs Frequency
        self.plot3 = pg.PlotWidget()
        self.plot3.setBackground("w")
        self.plot3.setLabel("left", "Gain (dB)")
        self.plot3.setLabel("bottom", "Frequency (Hz)")
        self.plot3.showGrid(x=True, y=True)
        self.curve3 = self.plot3.plot(pen=pg.mkPen('g', width=2), symbol='o', symbolSize=6)
        
        self.plot3.setYRange(-100, 20)
        self.plot3.setXRange(10, 50000)
        self.plot3.setLogMode(x=True)
        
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

        self.timer = QTimer()
        self.timer.timeout.connect(self.update_plot)
        self.timer.start(30)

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
        self.raw_packets.clear()
        self.freq_history.clear()
        self.gain_history.clear()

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
        self.stats_label.setText("Waveforms cleared")

    def clear_all_data(self):
        self.packet_buffer = []
        self.raw_packets.clear()
        self.freq_history.clear()
        self.gain_history.clear()
        self.update_gain_vs_freq_plot()
        self.stats_label.setText("All data cleared")

    # ================== DOWNLOAD RAW DATA ==================
    def download_raw_csv(self):
        if not self.raw_packets:
            self.stats_label.setText("No raw data to export!")
            return

        # Create DataFrame: Each row = one full packet
        df = pd.DataFrame(self.raw_packets)
        df.insert(0, 'Packet_ID', range(len(df)))   # Add packet number

        # Rename columns
        df.columns = ['Packet_ID'] + [f'Sample_{i}' for i in range(self.window_size)]

        # Generate default filename
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"raw_adc_data_{timestamp}.csv"

        options = QFileDialog.Options()
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Raw Data",
            default_name,
            "CSV Files (*.csv);;Excel Files (*.xlsx)",
            options=options
        )

        if file_path:
            try:
                if file_path.endswith('.xlsx'):
                    df.to_excel(file_path, index=False)
                    self.stats_label.setText(f"Raw data exported to Excel: {file_path}")
                else:
                    if not file_path.endswith('.csv'):
                        file_path += '.csv'
                    df.to_csv(file_path, index=False)
                    self.stats_label.setText(f"Raw data exported to CSV: {file_path}")
            except Exception as e:
                self.stats_label.setText(f"Export Error: {str(e)}")

    # ---------------- UPDATE GAIN vs FREQUENCY PLOT ---------------- #
    def update_gain_vs_freq_plot(self):
        self.plot3.clear()
        if len(self.freq_history) > 0:
            self.curve3 = self.plot3.plot(
                self.freq_history,
                self.gain_history,
                pen=pg.mkPen('g', width=2),
                symbol='o',
                symbolSize=7,
                symbolBrush=(0, 200, 0)
            )
        else:
            self.curve3 = self.plot3.plot([], [], pen=pg.mkPen('g', width=2))

        self.plot3.setYRange(-100, 20)

    def add_gain_vs_freq_point(self, frequency, gain_db):
        if frequency > 0:
            if len(self.freq_history) > 0 and abs(self.freq_history[-1] - frequency) < 1.0:
                self.gain_history[-1] = gain_db
                return
            
            self.freq_history.append(frequency)
            self.gain_history.append(gain_db)
            
            if len(self.freq_history) > self.max_points:
                self.freq_history.pop(0)
                self.gain_history.pop(0)
            
            if len(self.freq_history) > 1 and self.freq_history[-1] < self.freq_history[-2]:
                combined = sorted(zip(self.freq_history, self.gain_history))
                self.freq_history, self.gain_history = zip(*combined)
                self.freq_history = list(self.freq_history)
                self.gain_history = list(self.gain_history)

    # ---------------- MAIN UPDATE LOOP ---------------- #
    def update_plot(self):
        while not self.q.empty():
            try:
                val = self.q.get_nowait()
                self.packet_buffer.append(val)
            except:
                break

        if len(self.packet_buffer) >= self.window_size:
            # Store raw packet (before any slicing)
            raw_packet = self.packet_buffer[:self.window_size]
            self.raw_packets.append(raw_packet[:])   # ← Save raw copy

            data = np.array(raw_packet)
            
            ch1_raw = data[self.ch1_start_0:self.ch1_end_0]
            ch2_raw = data[self.ch2_start_0:self.ch2_end_0]
            
            if len(data) > self.freq_index_0:
                self.current_frequency = data[self.freq_index_0]

            ch1_v = ch1_raw * self.conversion_factor 
            ch2_v = ch2_raw * self.conversion_factor 

            self.current_vrms_ch1 = np.max(ch1_v) - np.min(ch1_v) if len(ch1_v) > 0 else 0.0
            self.current_vrms_ch2 = np.max(ch2_v) - np.min(ch2_v) if len(ch2_v) > 0 else 0.0

            if self.current_vrms_ch1 > 0.01:
                self.current_gain_db = 20 * np.log10(self.current_vrms_ch2 / self.current_vrms_ch1)
            else:
                self.current_gain_db = -100.0

            self.add_gain_vs_freq_point(self.current_frequency, self.current_gain_db)
            self.update_gain_vs_freq_plot()

            self.plot1.setTitle(
                f"<span style='color: blue;font-weight:500'>"
                f"Channel 1 - Input Signal (Samples {self.ch1_start}-{self.ch1_end}) | "
                f"VRMS = {self.current_vrms_ch1:.4f} V"
                f"</span>"
            )

            self.plot2.setTitle(
                f"<span style='color: blue;font-weight:500'>"
                f"Channel 2 - Output Signal (Samples {self.ch2_start}-{self.ch2_end}) | "
                f"VRMS = {self.current_vrms_ch2:.4f} V"
                f"</span>"
            )

            self.plot3.setTitle(
                f"<span style='color: blue;font-weight:500'>"
                f"Gain vs Frequency (Freq = {self.current_frequency:.1f} Hz) | "
                f"Gain = {self.current_gain_db:.2f} dB"
                f"</span>"
            )

            x1 = np.arange(self.ch1_start, self.ch1_end + 1)
            x2 = np.arange(self.ch2_start, self.ch2_end + 1)

            self.curve1.setData(x1, ch1_v)
            self.curve2.setData(x2, ch2_v)

            self.plot1.setXRange(self.ch1_start, self.ch1_end)
            self.plot2.setXRange(self.ch2_start, self.ch2_end)
            self.plot1.enableAutoRange(axis='y')
            self.plot2.enableAutoRange(axis='y')

            # Keep remaining data
            self.packet_buffer = self.packet_buffer[self.window_size:]


# ---------------- RUN ---------------- #
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())