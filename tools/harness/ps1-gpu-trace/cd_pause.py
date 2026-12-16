"""Test arbitration between a pending PS1 Pause command and a fast data sector."""
from hashlib import sha256

CDC = 'ccd9e3529ce21a9d4f0b96b0d40628737d50c4138a93b413eae2ef29a7b8accc'
WARM = '34cd46f209a0af05a24b85e290a7357c657082da2d738b23f29000f07adc2a1c'
ORIGINAL = '''void PS_CDC::HandlePlayRead(void)
{
 uint8 read_buf[2352 + 96];'''
GUARD = '''void PS_CDC::HandlePlayRead(void)
{
 // A fast sector can overtake the pending Pause before its command phase.
 // Leave the pipe and position untouched and retry at the next command event.
 if(EmucapProfile.cd_read > 1 && DriveStatus == DS_READING &&
    !(Mode & (MODE_CDDA | MODE_STRSND)) && PendingCommand == 0x09 &&
    PendingCommandCounter > 0 && PendingCommandPhase < 2)
 {
  PSRCounter = PendingCommandCounter;
  return;
 }

 uint8 read_buf[2352 + 96];'''


def instrument(psx):
    cdc = psx/'cdc.cpp'
    if cdc.is_symlink() or cdc.stat().st_nlink != 1:
        raise ValueError('expected independent CDC source')
    data = cdc.read_bytes()
    if sha256(data).hexdigest() != CDC or data.count(ORIGINAL.encode()) != 1:
        raise ValueError('unexpected CDC source')
    cdc.write_bytes(data.replace(ORIGINAL.encode(), GUARD.encode()))
    return [cdc]
