// M2.45: the one z-index scale. No scattered `z-[99999]` values.
export const Z = {
  base: 0,
  stickyHeader: 20,
  dockedPanel: 30,
  popover: 50,
  tooltip: 60,
  modalScrim: 80,
  modal: 90,
  toast: 100,
} as const
