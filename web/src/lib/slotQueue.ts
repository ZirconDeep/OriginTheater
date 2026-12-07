/**
 * Run at most `size` tasks at once; the rest wait their turn in arrival order.
 *
 * The browser limits concurrent connections per host, so plugin buttons cap
 * how many action requests are in flight at once.
 * A slot is always freed, whether a task finishes or throws.
 */
export class SlotQueue {
  private readonly size: number
  private readonly waiting: Array<() => void> = []
  private active = 0

  constructor(size: number) {
    this.size = size
  }

  get free(): number {
    return this.size - this.active
  }

  run<T>(task: () => Promise<T>): Promise<T> {
    if (this.active < this.size) {
      return this.start(task)
    }
    return new Promise<T>((resolve, reject) => {
      this.waiting.push(() => {
        this.start(task).then(resolve, reject)
      })
    })
  }

  private start<T>(task: () => Promise<T>): Promise<T> {
    this.active += 1
    const release = () => {
      this.active -= 1
      this.waiting.shift()?.()
    }
    return Promise.resolve().then(task).finally(release)
  }
}
