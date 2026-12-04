from agent.most_live_agent import MostLiveAgent


class MostOnlyAgent(MostLiveAgent):
    name = "Most Only"
    default_setup = "MOST_ONLY_CROSSOVER"
    state_path = "results/most_only_paper_state.json"
    required_regime = None
