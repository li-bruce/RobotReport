"""Sport-neutral fixed-team knockout with deterministic byes."""
from .common import assigned_sides, group, knockout, plan_cli
META = {'id': 'team_knockout', 'name': '组队淘汰赛', 'min_players': 2, 'max_players': 256,
        'description': '固定队伍，胜者晋级，负者淘汰。',
        'rules': '固定签表，非二次幂队伍轮空；每队人数与比分采用赛事保存的规则。'}


def build(participants, options, seed):
    entrants = assigned_sides(participants, options, seed, options['team_size'])
    if len(entrants) < 2:
        raise ValueError('至少需要两支完整队伍')
    matches, rounds = knockout(entrants)
    return {'groups': [group('A', entrants)], 'matches': matches, 'ranking': 'sides', 'final_number': rounds[-1][0]}


if __name__ == '__main__':
    plan_cli(build)
