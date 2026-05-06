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

        self.setWindowTitle("VRMS and Gain Analyzer")
        self.setGeometry(100, 100, 1450, 920)

        # Configuration - Updated indices based on requirements
        self.window_size = 1025  # Now expecting 1025 samples (1-512, 551-1024, plus freq at 1025)
        self.ch1_start = 1       # Channel 1 starts at index 1
        self.ch1_end = 512       # Channel 1 ends at index 512 (512 samples)
        self.ch2_start = 551     # Channel 2 starts at index 551
        self.ch2_end = 1024      # Channel 2 ends at index 1024 (474 samples)
        self.freq_index = 1025   # Frequency value at index 1025 (1-based indexing)
        
        # Convert to 0-based indexing for array access
        self.ch1_start_0 = self.ch1_start - 1
        self.ch1_end_0 = self.ch1_end
        self.ch2_start_0 = self.ch2_start - 1
        self.ch2_end_0 = self.ch2_end
        self.freq_index_0 = self.freq_index - 1

        self.packet_buffer = []
        self.ch1_buffer = []          # For 512 samples from channel 1

        # ADC to Voltage (assuming 12-bit ADC, 0-4095 -> 0-3.3V)
        self.conversion_factor = 3.3 / 4096 

        # History for Gain vs Frequency Plot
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

        self.stats_label = QLabel("Waiting for data...")
        top.addWidget(self.stats_label)

        layout.addLayout(top)

        # Plot 1: Channel 1 (samples 1-512)
        self.plot1 = pg.PlotWidget()
        self.plot1.setBackground("w")
        self.plot1.setTitle(f"Channel 1 - Input Signal (Samples {self.ch1_start}-{self.ch1_end})")
        self.plot1.setLabel("left", "Voltage (V)")
        self.plot1.setLabel("bottom", "Sample Number")
        self.plot1.showGrid(x=True, y=True)
        self.curve1 = self.plot1.plot(pen='b')
        layout.addWidget(self.plot1)

        # Plot 2: Channel 2 (samples 551-1024)
        self.plot2 = pg.PlotWidget()
        self.plot2.setBackground("w")
        self.plot2.setTitle(f"Channel 2 - Output Signal (Samples {self.ch2_start}-{self.ch2_end})")
        self.plot2.setLabel("left", "Voltage (V)")
        self.plot2.setLabel("bottom", "Sample Number")
        self.plot2.showGrid(x=True, y=True)
        self.curve2 = self.plot2.plot(pen='r')
        layout.addWidget(self.plot2)

        # Plot 3: Gain vs Frequency (using frequency from sample 1025)
        self.plot3 = pg.PlotWidget()
        self.plot3.setBackground("w")
        self.plot3.setTitle("Gain vs Frequency (Frequency from Sample 1025)")
        self.plot3.setLabel("left", "Gain (dB)")
        self.plot3.setLabel("bottom", "Frequency (Hz)")
        self.plot3.showGrid(x=True, y=True)
        self.curve3 = self.plot3.plot(pen=pg.mkPen('g', width=2), symbol='o', symbolSize=6)
        
        # Set ranges
        self.plot3.setYRange(-150, 20)
        self.plot3.setXRange(10, 50000)
        self.plot3.setLogMode(x=True)   # Log scale for frequency
        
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
        self.ch1_buffer = []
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
        self.ch1_buffer = []
        self.freq_history.clear()
        self.gain_history.clear()
        self.update_gain_vs_freq_plot()
        self.stats_label.setText("All data cleared")

    # ---------------- UPDATE GAIN vs FREQUENCY PLOT ---------------- #
    def update_gain_vs_freq_plot(self):
        """Update the gain vs frequency plot with current data"""
        if len(self.freq_history) > 0:
            # Clear and redraw the plot
            self.plot3.clear()
            self.curve3 = self.plot3.plot(
                self.freq_history,
                self.gain_history,
                pen=pg.mkPen('g', width=2),
                symbol='o',
                symbolSize=7,
                symbolBrush=(0, 200, 0)
            )
            
            # Update axis labels to show frequency range
            if len(self.freq_history) > 1:
                min_freq = min(self.freq_history)
                max_freq = max(self.freq_history)
                self.plot3.setLabel('bottom', f'Frequency (Hz) - Range: {min_freq:.1f} to {max_freq:.1f} Hz')

    def add_gain_vs_freq_point(self, frequency, gain_db):
        """Add a single point to the gain vs frequency plot"""
        if frequency > 0:  # Only add valid frequencies
            # Avoid duplicate frequencies
            if len(self.freq_history) > 0:
                # If frequency is very close to last one, update gain
                if abs(self.freq_history[-1] - frequency) < 1.0:
                    self.gain_history[-1] = gain_db
                    return
            
            # Add new point
            self.freq_history.append(frequency)
            self.gain_history.append(gain_db)
            
            # Maintain history limit
            if len(self.freq_history) > self.max_points:
                self.freq_history.pop(0)
                self.gain_history.pop(0)
            
            # Sort by frequency for better visualization
            if len(self.freq_history) > 1 and self.freq_history[-1] < self.freq_history[-2]:
                combined = sorted(zip(self.freq_history, self.gain_history))
                self.freq_history, self.gain_history = zip(*combined)
                self.freq_history = list(self.freq_history)
                self.gain_history = list(self.gain_history)

    # ---------------- MAIN UPDATE LOOP ---------------- #
    def update_plot(self):
        """Main update loop - processes serial data and updates all plots"""
        
        # Process all available serial data
        while not self.q.empty():
            try:
                val = self.q.get_nowait()
                self.packet_buffer.append(val)
            except:
                break

        # Process when we have a full window of data (1025 samples)
        if len(self.packet_buffer) >= self.window_size:
            # Take exactly 1025 samples
            data = np.array(self.packet_buffer[:self.window_size])
            
            # Extract channel data based on specified indices
            # Channel 1: samples 1-512 (indices 0-511 in 0-based)
            ch1_raw = data[self.ch1_start_0:self.ch1_end_0]
            
            # Channel 2: samples 551-1024 (indices 550-1023 in 0-based)
            ch2_raw = data[self.ch2_start_0:self.ch2_end_0]
            
            # Frequency value: sample 1025 (index 1024 in 0-based)
            if len(data) > self.freq_index_0:
                # Frequency is sent directly as a value (already in Hz)
                self.current_frequency = data[self.freq_index_0]
            else:
                self.current_frequency = 0.0

            # Convert ADC to voltage for channel data
            ch1_v = ch1_raw * self.conversion_factor 
            ch2_v = ch2_raw * self.conversion_factor 

            # Calculate VRMS using peak-to-peak
            if len(ch1_v) > 0:
                self.current_vrms_ch1 = np.max(ch1_v) - np.min(ch1_v)
            else:
                self.current_vrms_ch1 = 0.0
                
            if len(ch2_v) > 0:
                self.current_vrms_ch2 = np.max(ch2_v) - np.min(ch2_v)
            else:
                self.current_vrms_ch2 = 0.0

            # Calculate Gain in dB
            if self.current_vrms_ch1 > 0.01:
                self.current_gain_db = 20 * np.log10(self.current_vrms_ch2 / self.current_vrms_ch1)
            else:
                self.current_gain_db = -100.0  # Very low gain when input is too small

            # Add point to Gain vs Frequency plot using frequency from sample 1025
            self.add_gain_vs_freq_point(self.current_frequency, self.current_gain_db)
            
            # Update the plot display
            self.update_gain_vs_freq_plot()

            # Update waveform plots
            # X-axis values for plotting (original sample numbers)
            x1 = np.arange(self.ch1_start, self.ch1_end + 1)
            x2 = np.arange(self.ch2_start, self.ch2_end + 1)

            self.curve1.setData(x1, ch1_v)
            self.curve2.setData(x2, ch2_v)

            # Set axis ranges
            self.plot1.setXRange(self.ch1_start, self.ch1_end)
            self.plot2.setXRange(self.ch2_start, self.ch2_end)
            self.plot1.enableAutoRange(axis='y')
            self.plot2.enableAutoRange(axis='y')

            # Update status label
            self.stats_label.setText(
                f"Freq : {self.current_frequency:.2f} Hz | "
                f"VRMS Ch1 : {self.current_vrms_ch1:.4f} V | "
                f"VRMS Ch2 : {self.current_vrms_ch2:.4f} V | "
                f"Gain: {self.current_gain_db:.2f} dB | "
                f"Points: {len(self.gain_history)}"
            )

            # Slide the buffer for next iteration (move forward by window_size)
            self.packet_buffer = self.packet_buffer[self.window_size:]


# ---------------- RUN ---------------- #
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())