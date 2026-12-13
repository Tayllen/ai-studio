export async function api<T = any>(
  path: string
): Promise<T> {

  const response = await fetch(path, {
    cache: 'no-store',
    signal: AbortSignal.timeout(12000)
  })

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }

  return response.json()
}
