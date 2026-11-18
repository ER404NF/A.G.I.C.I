// M9.18: how an item's status reads. ACTIVE has no label because nothing happened to the item.
export const STATUS_LABEL: Record<string, string> = {
  UPDATED: 'Updated by the publisher',
  CORRECTED: 'Corrected',
  RETRACTED: 'Retracted',
  DELETED_AT_SOURCE: 'Removed by the publisher',
}

// Who said so: the collector saw the feed change, or a person recorded a judgement (with a note).
export const BASIS_LABEL: Record<string, string> = {
  PUBLISHER_FEED: 'seen in the feed',
  OPERATOR: 'recorded by a person',
}
