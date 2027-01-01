### AnyKernel3 script used by the Jarvis builder
## AnyKernel3 by osm0sis @ xda-developers (tools come from WildKernels/AnyKernel3)

### AnyKernel setup
# global properties
properties() { '
kernel.string=Jarvis GKI kernel
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
device.name1=
device.name2=
device.name3=
device.name4=
device.name5=
supported.versions=
supported.patchlevels=
'; } # end properties

### AnyKernel install
## boot shell variables
block=boot
is_slot_device=auto
ramdisk_compression=auto
patch_vbmeta_flag=auto
no_magisk_check=1

# import functions/variables and setup patching - see for reference (DO NOT REMOVE)
. tools/ak3-core.sh

# This Image must only replace a kernel of the same series.
running=$(cat /proc/version | awk '{print $3}')
case "$running" in
  @KERNEL_SERIES@.*) ;;
  *) abort "  -> Built for Linux @KERNEL_SERIES@, but this device runs $running. Nothing was flashed." ;;
esac

# GKI boot images carry no ramdisk on this layout: swap the kernel and keep the rest.
split_boot
if [ -f "$SPLITIMG/ramdisk.cpio" ]; then
  unpack_ramdisk
  write_boot
else
  flash_boot
fi
