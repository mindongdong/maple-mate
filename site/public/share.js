// 보내는 사람의 화면 (#368). 디스코드의 `보내기`가 `#send` 를 붙여 연다. 받은 사람에게는 아무 일도 하지 않는다.
if (location.hash === '#send') {
  history.replaceState(null, '', location.pathname) // 주소창에서 복사해도 받은 사람의 화면이 열린다
  const url = location.href
  const main = document.querySelector('main')
  main.replaceChildren(document.querySelector('template').content.cloneNode(true))
  const [send, copy] = main.querySelectorAll('button')
  const said = main.querySelector('[role=status]')

  const leadWithCopy = () => {
    send.classList.remove('mm-btn--main')
    copy.classList.add('mm-btn--main')
  }
  const copyOnly = () => {
    send.remove()
    leadWithCopy()
  }
  if (!navigator.share) copyOnly()
  else if (matchMedia('(pointer: fine)').matches) leadWithCopy()

  send.onclick = async () => {
    try {
      await navigator.share({ url })
    } catch (error) {
      if (error.name !== 'AbortError') copyOnly() // AbortError 는 그냥 닫은 것이다
    }
  }
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(url)
      said.textContent = '주소를 복사했어요'
    } catch {
      said.textContent = url
      getSelection().selectAllChildren(said)
    }
  }
}
