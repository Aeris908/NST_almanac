type ListPlace = {
  fullPath: string
  y: number
  search: string
}

let place: ListPlace | null = null

export function rememberListPlace(next: ListPlace) {
  place = next
}

export function listPlace() {
  return place
}
