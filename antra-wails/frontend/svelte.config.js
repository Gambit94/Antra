import { agentEvents } from './agent-events.js'
import sveltePreprocess from 'svelte-preprocess'

export default {
  // Consult https://github.com/sveltejs/svelte-preprocess
  // for more information about preprocessors
  preprocess: [agentEvents, sveltePreprocess()]
}
