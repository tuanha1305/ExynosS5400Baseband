"""Stage the pinned Mu SEC and memory PEIM with the Stallion handoff in a build directory."""

SEC_SHA = "3c54d7b49d19f3a1f2165e4547466af142a97402bc8677c34700a295852a91be"
MEMORY_SHA = "dced274a5e31484b647e643fa255439a9a6f6eb5fc210671233614ed80ef2edb"


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"unexpected Mu source near {old!r}")
    return text.replace(old, new)


def sec_source(text):
    text = replace(text, '#include "Sec.h"', '''#include "Sec.h"
#include "sec_fdt.h"
#ifdef STALLION_QEMU
VOID StallionSecResult (EFI_STATUS Status);
#endif''')
    for name in ("SecEntry", "SecMain", "InitializeMemory"):
        text = replace(text, f"{name} (VOID)", f"{name} (UINTN Dtb)")
    text = replace(text, "  SecMain ();", "  SecMain (Dtb);")
    # The S5P9875 platform hook writes DECON and the debug banner clears
    # the display. Neither can precede validation of the incoming tree.
    init = """  // Initialize Memory
  Status = InitializeMemory ();
  if (EFI_ERROR (Status)) {
    return;
  }

"""
    text = replace(text, init, "")
    text = replace(text, "  // Do Platform Specific Initialization", """  Status = InitializeMemory (Dtb);
#ifdef STALLION_QEMU
  StallionSecResult (Status);
  return;
#endif
  if (EFI_ERROR (Status)) {
    return;
  }

  // Do Platform Specific Initialization""")
    text = replace(text, '  LocateMemoryRegionByName ("DXE Heap", &UefiMemoryRegion);\n'
                         '  LocateMemoryRegionByName ("DXE_Heap", &UefiMemoryRegion);', """  Status = LocateMemoryRegionByName ("DXE Heap", &UefiMemoryRegion);
  if (EFI_ERROR (Status)) {
    Status = LocateMemoryRegionByName ("DXE_Heap", &UefiMemoryRegion);
    if (EFI_ERROR (Status)) {
      return Status;
    }
  }""")
    text = replace(text, "  // Initialize HOB List", """  struct boot_fdt Snapshot;
  Status = stallion_prepare (Dtb, UefiMemoryBase, UefiMemorySize, &Snapshot);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  // Initialize HOB List""")
    return replace(text, "  PrePeiSetHobList (HobList);", """  if (HobList == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }
  Status = PrePeiSetHobList (HobList);
  if (EFI_ERROR (Status)) {
    return Status;
  }
  Status = stallion_publish (&Snapshot);
  if (EFI_ERROR (Status)) {
    return Status;
  }""")


def memory_source(text):
    text = replace(text, "#include <Library/HobLib.h>", '''#include <Library/HobLib.h>
#include "sec_fdt.h"''')
    # SEC builds its own stack allocation HOB. The heap's page allocator
    # publishes the actual allocated pages, not one allocation for all RAM.
    text = replace(text, "  // Build Memory Allocation HOB", """  if (MemoryRegion.MemoryType == EfiConventionalMemory ||
      MemoryRegion.Address == FixedPcdGet64 (PcdCPUCoresStackBase)) {
    return;
  }

  // Build Memory Allocation HOB""")
    return replace(text, "  // Get Memory Map", """  if (!stallion_range_in_ram (stallion_snapshot (), UefiMemoryBase, UefiMemorySize)) {
    return EFI_ACCESS_DENIED;
  }

  // Get Memory Map""")
