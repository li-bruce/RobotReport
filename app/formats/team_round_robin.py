"""Sport-neutral fixed-team round robin, using a frozen team size."""
from .common import assigned_sides, group, number_matches, plan_cli, round_robin
META = {'id': 'team_round_robin', 'name': '组队循环赛', 'min_players': 2, 'max_players': 256,
        'description': '按人数组队，每两支队伍交手一次。',
        'rules': '胜场、局净胜、分净胜依次排序；相同则并列。每队人数与比分采用赛事保存的规则。'}


def build(participants, options, seed):
    entrants = assigned_sides(participants, options, seed, options['team_size'])
    if len(entrants) < 2:
        raise ValueError('至少需要两支完整队伍')
    return {'groups': [group('A', entrants)], 'matches': number_matches(round_robin(entrants, 'A')), 'ranking': 'sides'}


if __name__ == '__main__':
    plan_cli(build)
