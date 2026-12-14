"""Drive the running offline test viewport only. Stop on focus loss."""
import ctypes as ct
from ctypes import wintypes as wt
import time
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"postal2_f3_test/native"))
import check
from experiments.smoke import viewport


class Driver:
    def __init__(self,proc):
        self.proc=proc
        self.user=ct.windll.user32
        self.cursor=wt.POINT()
        self.user.GetCursorPos(ct.byref(self.cursor))
        self.hwnd=None

    def verify(self):
        if (self.proc.poll() is not None or not self.hwnd or self.user.GetForegroundWindow()!=self.hwnd
                or viewport(self.proc.pid)!=self.hwnd):
            raise RuntimeError("The offline test no longer has focus")

    def send(self,event):
        self.verify()
        if self.user.SendInput(1,ct.byref(event),ct.sizeof(event))!=1:
            raise OSError("The game did not accept input")

    def press(self,scan,duration=.13,extended=False):
        self.send(check.key_event(scan,False,extended))
        try:
            time.sleep(duration)
        finally:
            self.send(check.key_event(scan,True,extended))

    def enter(self):
        start=time.monotonic()
        while time.monotonic()-start<24 and self.proc.poll() is None:
            self.hwnd=viewport(self.proc.pid)
            if self.hwnd:
                break
            time.sleep(.1)
        if not self.hwnd:
            raise RuntimeError("No live POSTAL 2 viewport")
        time.sleep(1.5)
        self.user.ShowWindow(self.hwnd,9)
        self.user.BringWindowToTop(self.hwnd)
        for _ in range(12):
            self.user.SetForegroundWindow(self.hwnd)
            time.sleep(.22)
            if self.user.GetForegroundWindow()==self.hwnd:
                break
        self.verify()
        center=wt.POINT(640,360)
        self.user.ClientToScreen(self.hwnd,ct.byref(center))
        self.user.SetCursorPos(center.x,center.y)
        actual=wt.POINT()
        self.user.GetCursorPos(ct.byref(actual))
        if self.user.GetAncestor(self.user.WindowFromPoint(actual),2)!=self.hwnd:
            raise RuntimeError("Pointer outside game")
        self.send(check.mouse_event(0,0,2))
        time.sleep(.1)
        self.send(check.mouse_event(0,0,4))
        time.sleep(10)
        self.press(0x39,.2)
        time.sleep(3.2)
        self.press(0x39,.2)
        time.sleep(2.)
        self.press(0x58)  # F12=WriteToLog
        return self.hwnd

    def walk(self,seconds):
        started=time.monotonic()
        while time.monotonic()-started<seconds:
            for key,dx,dy in [(0x48,3,6),(0x50,-3,-6),(0x48,-4,5),(0x50,4,-5)]:
                self.press(key,.37,extended=True)
                for _ in range(8):
                    self.send(check.mouse_event(dx,dy,1))
                    time.sleep(.038)
                time.sleep(.38)
                if time.monotonic()-started>=seconds:
                    break

    def restore(self):
        self.user.SetCursorPos(self.cursor.x,self.cursor.y)
