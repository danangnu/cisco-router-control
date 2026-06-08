# Cisco Router Control - Hide Missing Cellular

After Check Status:
- Both Cellular0/0/0 and Cellular0/1/0 exist:
  show Restart Both, Restart 0/0/0, Restart 0/1/0.
- Only Cellular0/0/0 exists:
  show Restart 0/0/0 only.
- Only Cellular0/1/0 exists:
  show Restart 0/1/0 only.
- Neither exists:
  show one Activate Cellular button.

Missing hardware interfaces are not shown as Activate buttons.
Child interfaces Cellular0/0/1 and Cellular0/1/1 are ignored.
