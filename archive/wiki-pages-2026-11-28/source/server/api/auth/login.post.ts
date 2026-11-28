export default defineEventHandler(async (event) => {
  const body = await readBody(event)
  const username = readUsername(body?.username)
  const password = readPassword(body?.password)
  const user = await loginUser(event, username, password)
  return { user }
})
