# Minimal Stallion SEC map. FD, stack and heap placement must be supplied
# separately. The VM build supplies its own PL011 address instead of UART0.
[LibraryClasses]
  MemoryMapLib|StallionPkg/Library/MemoryMapLib/MemoryMapLib.inf

[PcdsFixedAtBuild]
  gEfiMdeModulePkgTokenSpaceGuid.PcdSerialRegisterBase|0x10870000
