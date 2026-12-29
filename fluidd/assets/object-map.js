// QIDI publishes compiled Fluidd assets. Keep this adapter separate so a new
// build can drop it once fluidd-core/fluidd#2152 is available in the sources.
import * as fluidd from './index-DIZwuwk8.js'

const Vue = fluidd.V
if (Vue?.version?.startsWith('2.') && Vue.mixin) {
  Vue.mixin({
    created() {
      // Only the Exclude Objects dialog in the two tested Q2 bundles.
      if (!['data-v-1d621943', 'data-v-df049a54'].includes(this.$options._scopeId)) return
      const { render } = this.$options
      if (!render || !this.cancelObject || !this.isPartExcluded || !this.isPartCurrent) return

      const view = Vue.observable({ list: false })
      this.$options.render = function (h) {
        const dialog = render.call(this, h)
        const card = dialog.componentOptions?.children?.[0]
        const content = card?.componentOptions ?? card
        if (!Array.isArray(content?.children)) return dialog
        const map = objectMap(this, h)
        if (!map) return dialog

        const labels = this.$i18n.locale.startsWith('ru') ? ['Карта', 'Список'] : ['Map', 'List']
        const tabs = labels.map((label, index) => {
          const active = view.list === Boolean(index)
          return h('button', {
            key: label,
            attrs: { type: 'button', 'aria-pressed': String(active) },
            class: ['px-4', 'py-2', 'text-button', { 'primary--text': active }],
            style: { borderBottom: active ? '2px solid currentColor' : '2px solid transparent' },
            on: { click: () => { view.list = Boolean(index) } }
          }, [label])
        })
        content.children = [h('div', { class: 'my-2' }, tabs), ...(view.list ? content.children : [map])]
        return dialog
      }
    }
  })
}

function objectMap(vm, h) {
  const getters = vm.$store.getters
  const parts = getters['parts/getParts']
  const bed = getters['printer/getBedSize']
  const flip = vm.$store.state.config.uiSettings.gcodePreview?.flip
  if (!bed || !flip || !vm.parts?.length || !getters['parts/getPartSVG']) return
  const { minX, minY, maxX, maxY } = bed
  const width = maxX - minX
  const height = maxY - minY
  if (!(width > 0 && height > 0)) return

  // Keep the complete list if any copy would be missing from the map.
  const inside = p => p && Number.isFinite(p.x) && Number.isFinite(p.y) &&
    p.x >= minX && p.x <= maxX && p.y >= minY && p.y <= maxY
  if (!vm.parts.every(name => {
    const part = parts?.[name]
    return inside(part?.target) && part.outline?.length >= 3 && part.outline.every(inside)
  })) return

  const x = flip.horizontal ? minX + maxX : 0
  const y = flip.vertical ? minY + maxY : 0
  const transform = `translate(${x} ${y}) scale(${flip.horizontal ? -1 : 1} ${flip.vertical ? -1 : 1})`
  const paths = vm.parts.map(name => {
    const disabled = vm.isPartExcluded(name)
    const color = disabled ? '#929292' : vm.isPartCurrent(name) ? '#20a6d5' : '#43ad59'
    const select = () => {
      if (!vm.isPartExcluded(name) && getters['parts/getParts'][name] === parts[name]) {
        confirmPart(vm, parts[name])
      }
    }
    // This version of vuetify-confirm accepts Enter on document keyup.
    // Open on release and stop that release from also confirming the action.
    const key = event => {
      if (event.key !== 'Enter' && event.key !== ' ') return
      event.preventDefault()
      event.stopPropagation()
      if (event.type === 'keyup') select()
    }
    return h('path', {
      key: name,
      attrs: {
        role: 'button', 'aria-label': name, 'aria-disabled': String(disabled),
        tabindex: disabled ? -1 : 0, fill: color, stroke: color,
        'fill-opacity': disabled ? 0.12 : 0.78, 'stroke-width': 0.9,
        'stroke-dasharray': disabled ? '3 2' : undefined, d: getters['parts/getPartSVG'](name)
      },
      style: { cursor: disabled ? 'default' : 'pointer' },
      on: { click: select, keydown: key, keyup: key }
    }, [h('title', [name])])
  })
  return h('svg', {
    attrs: { viewBox: [minX, minY, width, height].join(' '), 'aria-label': vm.$tc('app.gcode.label.exclude_object') },
    style: { display: 'block', width: '100%', maxHeight: '60vh', touchAction: 'manipulation' }
  }, [
    h('rect', { attrs: { x: minX, y: minY, width, height, fill: 'none', stroke: 'currentColor', 'stroke-opacity': 0.5 } }),
    h('g', { attrs: { transform } }, paths)
  ])
}

// Delegate command construction and dispatch to the original dialog. Decorate
// only its synchronous confirmation request, leaving the list action intact.
function confirmPart(vm, part) {
  const confirm = vm.$confirm
  vm.$confirm = async (message, options) => {
    const name = part.name.replace(/[<>&]/g, '_')
    const accepted = await confirm.call(vm, message + ' ' + name, options)
    return accepted && vm.open && !vm.isPartExcluded(part.name) &&
      vm.$store.getters['parts/getParts'][part.name] === part
  }
  try {
    return vm.cancelObject(part.name)
  } finally {
    vm.$confirm = confirm
  }
}
