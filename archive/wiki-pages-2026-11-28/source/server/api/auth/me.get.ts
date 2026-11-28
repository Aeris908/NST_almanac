export default defineEventHandler(async (event) => {
  return { user: await currentUser(event) }
})
