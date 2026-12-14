/* Layout probe for the Windows storage structures EvactisUnlocker parses.
 * Build: x86_64-w64-mingw32-gcc -S -O0 winioctl_layout.c ; read the .quad values.
 * Result (2026-12-14, mingw-w64 13): 10 12 16 24 28 7 12 24 4 48 144 8 16 24 32 0 1 2
 * 2954240 458912 458832 2953344 12 4 20 12 32 (see NativeMethods.cs). */
#include <windows.h>
#include <winioctl.h>
#include <dbt.h>
#include <stddef.h>
const long long v[] = {
 offsetof(STORAGE_DEVICE_DESCRIPTOR, RemovableMedia), offsetof(STORAGE_DEVICE_DESCRIPTOR, VendorIdOffset),
 offsetof(STORAGE_DEVICE_DESCRIPTOR, ProductIdOffset), offsetof(STORAGE_DEVICE_DESCRIPTOR, SerialNumberOffset),
 offsetof(STORAGE_DEVICE_DESCRIPTOR, BusType), BusTypeUsb, sizeof(STORAGE_PROPERTY_QUERY),
 offsetof(DISK_GEOMETRY_EX, DiskSize),
 offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionCount), offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionEntry),
 sizeof(PARTITION_INFORMATION_EX), offsetof(PARTITION_INFORMATION_EX, StartingOffset),
 offsetof(PARTITION_INFORMATION_EX, PartitionLength), offsetof(PARTITION_INFORMATION_EX, PartitionNumber),
 offsetof(PARTITION_INFORMATION_EX, Mbr.PartitionType), PARTITION_STYLE_MBR, PARTITION_STYLE_GPT, PARTITION_STYLE_RAW,
 IOCTL_STORAGE_QUERY_PROPERTY, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, IOCTL_STORAGE_GET_DEVICE_NUMBER,
 sizeof(STORAGE_DEVICE_NUMBER), offsetof(STORAGE_DEVICE_NUMBER, DeviceNumber), sizeof(DEV_BROADCAST_VOLUME),
 offsetof(DEV_BROADCAST_VOLUME, dbcv_unitmask), sizeof(DEV_BROADCAST_DEVICEINTERFACE_W),
};
