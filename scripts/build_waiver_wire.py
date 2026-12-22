import csv
import io
import json
import math
import re
import unicodedata
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path


SOURCE = Path('nfl-stats.json')
OWNERSHIP_SOURCE = Path('waiver_wire_ownership.json')
OUTPUT = Path('waiver_wire_candidates.json')
SNAPSHOT_DIR = Path('data/waiver_snapshots')

OWNERSHIP_CUTOFF = 60
VALID_PLATFORMS = ('espn', 'yahoo', 'sleeper')
ESPN_URL = ('https://lm-api-reads.fantasy.espn.com/apis/v3/'
            'games/ffl/seasons/2026/players?scoringPeriodId=0&view=kona_player_info')
SLEEPER_PLAYERS_URL = 'https://api.sleeper.app/v1/players/nfl'
SLEEPER_API_SOURCE = 'Sleeper public NFL player directory'
POSITION_IDS = {1: 'QB', 2: 'RB', 3: 'WR', 4: 'TE'}
FRESHNESS_HOURS = 36
NFLVERSE_INJURIES_URL = ('https://github.com/nflverse/nflverse-data/releases/'
                          'download/injuries/injuries_{season}.csv')
NFLVERSE_SCHEDULE_URL = (
    'https://raw.githubusercontent.com/'
    'nflverse/nfldata/master/data/games.csv'
)
# ESPN fantasy injuryStatus is an early warning, NOT official game-day clearance.
ESPN_UNAVAILABLE_STATUSES = {'OUT', 'DOUBTFUL', 'INJURY_RESERVE', 'IR', 'SUSPENSION', 'SUSPENDED', 'PUP', 'NFI'}


def normalized_name(value):
    text = unicodedata.normalize('NFKD', str(value or ''))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace('’', "'")
    text = re.sub(r'[^a-z0-9]', '', text)
    return text
def fetch_sleeper_player_matches(players):
    """Match Sleeper NFL players using verified GSIS identifiers."""
    request = urllib.request.Request(
        SLEEPER_PLAYERS_URL,
        headers={'User-Agent': 'Mozilla/5.0'},
    )

    with urllib.request.urlopen(request, timeout=45) as response:
        sleeper_players = json.load(response)

    if not isinstance(sleeper_players, dict) or len(sleeper_players) < 1000:
        raise RuntimeError('Sleeper player directory response is incomplete.')

    by_gsis = defaultdict(list)

    for sleeper_id, record in sleeper_players.items():
        if not isinstance(record, dict):
            continue

        gsis_id = str(record.get('gsis_id') or '').strip()
        if gsis_id:
            by_gsis[gsis_id].append({
                'sleeper_id': sleeper_id,
                'position': record.get('position'),
                'team': record.get('team'),
            })
    
    by_name_position = defaultdict(list)
    for sleeper_id, record in sleeper_players.items():
        if not isinstance(record, dict):
            continue
        name = record.get('full_name') or ''
        position = record.get('position')
        if name and position:
            by_name_position[(normalized_name(name), position)].append(
                (sleeper_id, record.get('gsis_id'), record.get('team'))
            )

    missing_gsis = 0
    name_matches = 0
    name_ambiguous = 0
    team_matches = 0
    team_mismatches = 0
    team_missing = 0

    for player_id, player in players.items():
        if player_id in by_gsis:
            continue

        missing_gsis += 1
        name = player.get('name') or player.get('player_name') or ''
        position = player.get('position')
        alternatives = by_name_position.get(
            (normalized_name(name), position), []
        )

        if len(alternatives) == 1:
            name_matches += 1
            sleeper_team = alternatives[0][2]
            data_team = player.get('team')

            if not sleeper_team or not data_team:
                team_missing += 1
            elif sleeper_team == data_team:
                team_matches += 1
            else:
                team_mismatches += 1
        elif len(alternatives) > 1:
            name_ambiguous += 1
    print(
        f'Sleeper fallback diagnostic: '
        f'{missing_gsis} players without GSIS hits, '
        f'{name_matches} unique name/position matches, '
        f'{name_ambiguous} ambiguous name/position matches.'
    )
    print(
        f'Sleeper team verification: '
        f'{team_matches} matching teams, '
        f'{team_mismatches} mismatched teams, '
        f'{team_missing} missing team values.'
    )            
    matches = {}
    ambiguous = 0
    gsis_hits = 0
    position_mismatches = 0
    fallback_matches = 0

    for player_id, player in players.items():
        records = by_gsis.get(str(player_id), [])

        if records:
            continue

        name = player.get('name') or player.get('player_name') or ''
        position = player.get('position')
        data_team = player.get('team')

        alternatives = by_name_position.get(
            (normalized_name(name), position), []
        )

        if len(alternatives) != 1 or not data_team:
            continue

        sleeper_id, sleeper_gsis, sleeper_team = alternatives[0]

        if sleeper_team != data_team:
            continue

        if sleeper_gsis and str(sleeper_gsis) != str(player_id):
            continue

        matches[player_id] = sleeper_id
        fallback_matches += 1

    print(f'Sleeper accepted fallback matches: {fallback_matches}')

    for player_id, player in players.items():

        records = by_gsis.get(str(player_id), [])

        if len(records) != 1:
            if len(records) > 1:
                ambiguous += 1
            continue

        gsis_hits += 1
        record = records[0]

        if record['position'] != player.get('position'):
            position_mismatches += 1
            continue


        matches[player_id] = record['sleeper_id']

    print(
        f'Sleeper: {len(sleeper_players)} directory records, '
        f'{gsis_hits - position_mismatches} direct GSIS matches, '
        f'{fallback_matches} fallback matches, '
        f'{len(matches)} total matched players, '
        f'{ambiguous} ambiguous.'
    )
    print(
        f'Sleeper match diagnostics: '
        f'{gsis_hits} unique GSIS ID hits, '
        f'{position_mismatches} position mismatches, '
        f'{len(players)} Data Daddy player records.'
    )
            
    return matches

def fetch_nfl_schedule(season):
    """Return regular-season team/week schedule coverage."""
    request = urllib.request.Request(
        NFLVERSE_SCHEDULE_URL,
        headers={'User-Agent': 'Mozilla/5.0'},
    )

    with urllib.request.urlopen(request, timeout=45) as response:
        payload = response.read().decode('utf-8-sig')

    reader = csv.DictReader(io.StringIO(payload))
    required = {
        'season', 'week', 'game_type',
        'home_team', 'away_team',
    }

    if not required.issubset(set(reader.fieldnames or [])):
        raise ValueError('NFL schedule is missing required columns')

    team_weeks = defaultdict(set)
    team_opponents = defaultdict(dict)
    team_home_away = defaultdict(dict)
    game_count = 0

    for row in reader:
        try:
            row_season = int(row['season'])
            row_week = int(row['week'])
        except (TypeError, ValueError):
            continue

        if row_season != int(season):
            continue

        if row['game_type'] != 'REG':
            continue

        if row_week < 1:
            continue

        home_team = str(row['home_team'] or '').strip().upper()
        away_team = str(row['away_team'] or '').strip().upper()

        if not home_team or not away_team:
            continue

        team_home_away[home_team][row_week] = 'home'
        team_home_away[away_team][row_week] = 'away'
        team_weeks[home_team].add(row_week)
        team_weeks[away_team].add(row_week)
        team_opponents[home_team][row_week] = away_team
        team_opponents[away_team][row_week] = home_team
        game_count += 1

    if game_count < 200:
        raise ValueError(
            'NFL schedule coverage insufficient for requested season'
        )

    return team_weeks, team_opponents, team_home_away, game_count
            
def fetch_espn_ownership(players):
    params = {
        "players": {
            "limit": 2000,
            "sortPercOwned": {
                "sortPriority": 1,
                "sortAsc": False,
            },
        },
    }

    request = urllib.request.Request(
        ESPN_URL,
        headers={
            "Accept": "application/json",
            "X-Fantasy-Filter": json.dumps(params),
            "User-Agent": "Mozilla/5.0",
        },
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        espn_players = json.load(response)
    if not isinstance(espn_players, list) or len(espn_players) < 500:
        raise RuntimeError('ESPN player pool response is incomplete.')

    # Establish ESPN proTeamId -> NFL team abbreviation using independent,
    # exact name + position matches. Require a clear consensus per team.
    nfl_by_identity = defaultdict(list)
    for pid, player in players.items():
        position = str(player.get('position') or '').upper()
        name = normalized_name(player.get('name'))
        team = str(player.get('team') or '').upper()
        if position in POSITION_IDS.values() and name and team:
            nfl_by_identity[(name, position)].append((pid, team))

    votes = defaultdict(Counter)
    for player in espn_players:
        if not isinstance(player, dict):
            continue
        position = POSITION_IDS.get(player.get('defaultPositionId'))
        key = (normalized_name(player.get('fullName')), position)
        matches = nfl_by_identity.get(key, [])
        espn_team = player.get('proTeamId')
        if len(matches) == 1 and isinstance(espn_team, int) and espn_team > 0:
            votes[espn_team][matches[0][1]] += 1

    team_map = {}
    for espn_id, counts in votes.items():
        top = counts.most_common(2)
        if top and top[0][1] >= 3 and (len(top) == 1 or top[0][1] >= 3 * top[1][1]):
            team_map[espn_id] = top[0][0]
    # Do not allow multiple ESPN team IDs to resolve to the same NFL team.
    reverse_counts = Counter(team_map.values())
    team_map = {eid: team for eid, team in team_map.items()
                if reverse_counts[team] == 1}

    by_identity = defaultdict(list)
    for espn_player in espn_players:
        if not isinstance(espn_player, dict):
            continue
        position = POSITION_IDS.get(espn_player.get('defaultPositionId'))
        team = team_map.get(espn_player.get('proTeamId'))
        key = (normalized_name(espn_player.get('fullName')), position, team)
        if position and team and key[0]:
            by_identity[key].append(espn_player)

    checked_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    verified = {}
    injury_reports = {}
    unmatched = 0
    ambiguous = 0
    for player_id, player in players.items():
        position = str(player.get('position') or '').upper()
        team = str(player.get('team') or '').upper()
        key = (normalized_name(player.get('name')), position, team)
        matches = by_identity.get(key, [])
        if len(matches) > 1:
            ambiguous += 1
            continue
        if not matches:
            unmatched += 1
            continue
        espn_record = matches[0]
        raw_status = espn_record.get('injuryStatus')
        if isinstance(raw_status, str) and raw_status.strip():
            status = raw_status.strip().upper()
            injury_reports[player_id] = {
                'status': status,
                'source': ESPN_URL,
                'checked_at': checked_at,
                'source_type': 'fantasy_player_feed_not_official_inactives',
            }
        record = espn_record.get('ownership')
        if not isinstance(record, dict):
            continue
        value = record.get('percentOwned')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            continue
        verified[player_id] = {'espn': {
            'percent': round(float(value), 2),
            'source': ESPN_URL,
            'checked_at': checked_at,
        }}

    print(f'ESPN: {len(espn_players)} players, {len(team_map)} mapped teams, '
          f'{len(verified)} verified ownership matches, '
          f'{unmatched} unmatched, {ambiguous} ambiguous.')
    if len(team_map) < 20 or len(verified) < 100:
        raise RuntimeError('ESPN coverage insufficient; refusing to publish ownership.')
    return verified, injury_reports, checked_at


def fetch_nflverse_injuries(season, week):
    """Read third-party injury evidence; never treat it as official clearance.

    The CSV has no publication or report timestamp. Retrieval time only proves
    when this script downloaded it, not when its observations were updated.
    """
    url = NFLVERSE_INJURIES_URL.format(season=int(season))
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(request, timeout=45) as response:
        payload = response.read()
    reader = csv.DictReader(io.StringIO(payload.decode('utf-8-sig')))
    required = {'season', 'week', 'gsis_id', 'team', 'report_status',
                'practice_status', 'report_primary_injury', 'practice_primary_injury'}
    if not required.issubset(set(reader.fieldnames or [])):
        raise ValueError('nflverse injury CSV is missing required columns')
    matched_week = []
    for row in reader:
        try:
            if int(row['season']) == int(season) and int(row['week']) == int(week):
                matched_week.append(row)
        except (TypeError, ValueError):
            continue
    if not matched_week:
        raise ValueError('nflverse injury CSV has no rows for requested season/week')
    by_id = defaultdict(list)
    for row in matched_week:
        if row.get('gsis_id'):
            by_id[row['gsis_id']].append(row)
    retrieved_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
    return by_id, {'source': url, 'retrieved_at': retrieved_at,
                   'report_updated_at': None, 'freshness': 'unverified_no_report_timestamp',
                   'week_record_count': len(matched_week)}


def nflverse_injury_evidence(player_id, team, reports, metadata):
    """Attach evidence only for unique ID and team matches; do not infer health."""
    rows = reports.get(player_id, [])
    matches = [row for row in rows if row.get('team') == team]
    result = {
        'nflverse_injury_match': 'not_listed',
        'nflverse_practice_status': None,
        'nflverse_practice_injury': None,
        'nflverse_game_status': None,
        'nflverse_report_injury': None,
        'nflverse_source': metadata.get('source'),
        'nflverse_retrieved_at': metadata.get('retrieved_at'),
        'nflverse_report_updated_at': None,
        'nflverse_freshness': metadata.get('freshness', 'unavailable'),
    }
    if not rows:
        return result
    if len(matches) != 1 or len(rows) != 1:
        result['nflverse_injury_match'] = 'ambiguous_or_team_mismatch'
        return result
    row = matches[0]
    result.update({
        'nflverse_injury_match': 'matched',
        'nflverse_practice_status': row.get('practice_status') or None,
        'nflverse_practice_injury': row.get('practice_primary_injury') or None,
        'nflverse_game_status': row.get('report_status') or None,
        'nflverse_report_injury': row.get('report_primary_injury') or None,
    })
    return result
def teammate_injury_evidence(player_id, team, position, players,
                             injury_reports, nflverse_reports,
                             opportunities, season, target_week):
    """Collect injury signals and measured teammate usage, not assumed roles."""
    evidence = []

    for teammate_id, teammate in players.items():
        if teammate_id == player_id:
            continue

        if str(teammate.get('team') or '').strip().upper() != team:
            continue

        if teammate.get('position') != position:
            continue

        espn_report = injury_reports.get(teammate_id, {})
        nflverse_rows = nflverse_reports.get(teammate_id, [])

        matched_rows = [
            row for row in nflverse_rows
            if str(row.get('team') or '').strip().upper() == team
        ]

        if not espn_report and not matched_rows:
            continue

        games = opportunities.get(teammate_id, {}).get('games', [])
        recent_games = sorted(
            [
                game for game in games
                if int(game.get('season') or 0) == int(season)
                and int(game.get('week') or 0) < int(target_week)
            ],
            key=lambda game: int(game.get('week') or 0),
            reverse=True
        )[:3]

        usage = usage_role_evidence(recent_games, position)

        evidence.append({
            'player_id': teammate_id,
            'name': teammate.get('name'),
            'position': position,
            'team': team,
            'espn_status': espn_report.get('status'),
            'espn_checked_at': espn_report.get('checked_at'),
            'nflverse_reports': [
                {
                    'game_status': row.get('report_status'),
                    'practice_status': row.get('practice_status'),
                    'injury': (
                        row.get('report_primary_injury')
                        or row.get('practice_primary_injury')
                    ),
                }
                for row in matched_rows
            ],
            'recent_usage': usage,
            'starter_role_verified': False,
            'expected_games_missed': None,
            'return_timetable_verified': False,
        })

    return evidence
def classify_teammate_injury_opportunity(teammates, position):
    """Classify flagged teammate workload, not projected replacement volume."""
    metric = (
        'pass_attempts' if position == 'QB'
        else 'carries' if position == 'RB'
        else 'targets'
    )
    high_threshold = 25 if position == 'QB' else (10 if position == 'RB' else 6)
    moderate_threshold = 15 if position == 'QB' else (5 if position == 'RB' else 3)

    considered = []
    for teammate in teammates:
        status = str(teammate.get('espn_status') or '').upper()
        if status not in ESPN_UNAVAILABLE_STATUSES:
            continue

        usage = teammate.get('recent_usage') or {}
        sample = usage.get('usage_sample_games') or 0
        averages = usage.get('usage_recent_3_game_averages') or {}
        average = finite_number(averages.get(metric))

        if sample < 2 or average is None:
            continue

        considered.append({
            'name': teammate.get('name'),
            'status': status,
            'average': average,
            'sample_games': sample,
        })

    strongest = max(
        considered,
        key=lambda item: item['average'],
        default=None,
    )

    if strongest is None:
        level = 'Unverified'
    elif strongest['average'] >= high_threshold:
        level = 'High'
    elif strongest['average'] >= moderate_threshold:
        level = 'Moderate'
    else:
        level = 'Low'

    return {
        'level': level,
        'metric': metric,
        'basis': strongest,
        'method': 'largest_flagged_teammate_recent_average',
        'minimum_sample_games': 2,
        'verified_replacement_role': False,
        'projected_transferred_opportunities': None,
        'interpretation': 'Historical teammate usage only; opportunity transfer unverified',
    }
def assess_candidate_injury_opportunity(games, position, teammates):
    """Separate teammate injury flags from observed candidate usage growth."""
    metric = (
        'pass_attempts' if position == 'QB'
        else 'carries' if position == 'RB'
        else 'targets'
    )

    flagged = [
        teammate for teammate in teammates
        if str(teammate.get('espn_status') or '').upper()
        in ESPN_UNAVAILABLE_STATUSES
    ]

    latest = None
    baseline = None
    change = None
    previous_sample = 0

    if games:
        latest = finite_number(games[0].get(metric))
        previous_values = [
            value
            for game in games[1:4]
            if (value := finite_number(game.get(metric))) is not None
        ]
        previous_sample = len(previous_values)

        if latest is not None and previous_sample >= 2:
            baseline = sum(previous_values) / previous_sample
            change = latest - baseline

    if change is None:
        usage_trend = 'insufficient_data'
    elif change >= 1:
        usage_trend = 'increasing'
    elif change <= -1:
        usage_trend = 'decreasing'
    else:
        usage_trend = 'stable'

    if flagged:
        availability = 'espn_unavailable_flag_requires_verification'
    elif teammates:
        availability = 'no_qualifying_espn_unavailable_flag'
    else:
        availability = 'no_matched_teammate_injury_evidence'

    if flagged and usage_trend == 'increasing':
        signal = 'injury_flag_and_observed_usage_growth'
    elif flagged and usage_trend == 'stable':
        signal = 'injury_flag_without_material_usage_growth'
    elif flagged and usage_trend == 'decreasing':
        signal = 'injury_flag_with_declining_usage'
    elif flagged:
        signal = 'injury_flag_usage_trend_unverified'
    elif usage_trend == 'increasing':
        signal = 'usage_growth_without_qualifying_injury_flag'
    else:
        signal = 'no_combined_injury_usage_signal'

    return {
        'signal': signal,
        'availability_evidence': availability,
        'flagged_teammates': [
            {
                'name': teammate.get('name'),
                'espn_status': teammate.get('espn_status'),
            }
            for teammate in flagged
        ],
        'candidate_usage': {
            'metric': metric,
            'latest': round(latest, 2) if latest is not None else None,
            'previous_average': (
                round(baseline, 2) if baseline is not None else None
            ),
            'change': round(change, 2) if change is not None else None,
            'previous_sample_games': previous_sample,
            'trend': usage_trend,
        },
        'role_evidence': 'usage_trend_only_replacement_role_unverified',
        'official_availability_verified': False,
        'replacement_role_verified': False,
        'injury_caused_usage_change_verified': False,
        'projected_transferred_opportunities': None,
        'interpretation': (
            'ESPN teammate injury flags and candidate usage trends are '
            'separate observations; causation and future role are unverified.'
        ),
    }




def load_ownership():
    if not OWNERSHIP_SOURCE.exists():
        return {}
    data = json.loads(OWNERSHIP_SOURCE.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('players', {}), dict):
        raise ValueError('Ownership file must contain a players object.')
    return data.get('players', {})


def verified_ownership(record):
    verified = {}
    if not isinstance(record, dict):
        return verified
    now = datetime.now(timezone.utc)
    for platform in VALID_PLATFORMS:
        entry = record.get(platform)
        if not isinstance(entry, dict):
            continue
        value, source, checked_at = (entry.get('percent'), entry.get('source'),
                                     entry.get('checked_at'))
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 <= value <= 100 or not isinstance(source, str)
                or not source.strip() or not isinstance(checked_at, str)):
            continue
        try:
            timestamp = datetime.fromisoformat(checked_at.replace('Z', '+00:00'))
            if timestamp.tzinfo is None:
                continue
            age = now - timestamp.astimezone(timezone.utc)
            if not timedelta(0) <= age <= timedelta(hours=FRESHNESS_HOURS):
                continue
        except ValueError:
            continue
        verified[platform] = {'percent': round(float(value), 2),
                              'source': source.strip(), 'checked_at': checked_at}
    return verified


def ownership_summary(record):
    verified = verified_ownership(record)
    if not verified:
        return {'espn_rostered': None, 'yahoo_rostered': None,
                'sleeper_rostered': None, 'average_rostered': None,
                'ownership_eligible': None, 'ownership_sources': {},
                'ownership_source_count': 0}
    average = sum(item['percent'] for item in verified.values()) / len(verified)
    return {'espn_rostered': verified.get('espn', {}).get('percent'),
            'yahoo_rostered': verified.get('yahoo', {}).get('percent'),
            'sleeper_rostered': verified.get('sleeper', {}).get('percent'),
            'average_rostered': round(average, 2),
            'ownership_eligible': average <= OWNERSHIP_CUTOFF,
            'ownership_sources': verified, 'ownership_source_count': len(verified)}



def finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def percentile_scores(candidates, field):
    """Relative 0-100 evidence score; missing data stays missing."""
    available = sorted({value for candidate in candidates
                        if (value := finite_number(candidate.get(field))) is not None})
    if not available:
        return {}
    if len(available) == 1:
        return {available[0]: 50.0}
    return {value: round(100 * index / (len(available) - 1), 2)
            for index, value in enumerate(available)}


def rank_eligible_candidates(candidates):
    """Position-relative evidence ranking; not final pickup recommendations."""
    eligible = [c for c in candidates if c['ownership_eligible'] is True]
    weights = {
        'opportunity_change': 0.45,
        'recent_average_ppr': 0.35,
        'latest_opportunity': 0.20,
    }
    by_position = defaultdict(list)
    for candidate in eligible:
        by_position[candidate['position']].append(candidate)
    position_maps = {
        position: {
            field: percentile_scores(group, field)
            for field in weights
        }
        for position, group in by_position.items()
    }
    for candidate in eligible:
        evidence = {}
        missing = []
        for field, weight in weights.items():
            value = finite_number(candidate.get(field))
            if value is None:
                missing.append(field)
                continue
            percentile = position_maps[candidate['position']][field][value]
            evidence[field] = {
                'value': round(value, 2),
                'percentile': percentile,
                'weight': weight,
            }
        # Fixed denominator: missing evidence receives no credit rather than
        # allowing strong known metrics to inflate the overall score.
        score = sum(item['percentile'] * item['weight']
                    for item in evidence.values())
        candidate['waiver_evidence_score'] = round(score, 2)
        candidate['waiver_evidence'] = evidence
        candidate['waiver_missing_evidence'] = missing
        candidate['waiver_evidence_coverage'] = round(
            sum(item['weight'] for item in evidence.values()), 2
        )
        candidate['waiver_rank_status'] = 'preliminary_not_injury_verified'
        candidate['waiver_scoring_scope'] = 'within_position'

    eligible.sort(key=lambda c: (
        -c['waiver_evidence_score'],
        -c['waiver_evidence_coverage'],
        -(finite_number(c.get('opportunity_change')) or 0),
        str(c.get('name') or '').lower(),
        str(c.get('player_id') or ''),
    ))
    for index, candidate in enumerate(eligible, 1):
        candidate['preliminary_waiver_rank'] = index
        candidate['preliminary_position_rank'] = 0
    for position in POSITION_IDS.values():
        for index, candidate in enumerate(
            (c for c in eligible if c['position'] == position), 1
        ):
            candidate['preliminary_position_rank'] = index
    return eligible


def usage_role_evidence(games, position):
    """Measured recent usage only; never infer official starting status."""
    recent = games[:3]
    fields = ('pass_attempts', 'carries', 'targets', 'receptions')
    history = []
    for game in recent:
        metrics = {}
        for field in fields:
            value = finite_number(game.get(field))
            metrics[field] = round(value, 2) if value is not None else None
        history.append({'season': game.get('season'), 'week': game.get('week'), **metrics})
    averages = {}
    for field in fields:
        values = [entry[field] for entry in history if entry[field] is not None]
        averages[field] = round(sum(values) / len(values), 2) if values else None
    return {
        'usage_evidence_status': 'measured_usage_only_not_role_verified',
        'usage_sample_games': len(history),
        'usage_weekly_history': history,
        'usage_recent_3_game_averages': averages,
        'usage_primary_metric': 'pass_attempts' if position == 'QB' else ('carries' if position == 'RB' else 'targets'),
        'offensive_snap_share': None,
        'official_depth_chart_role': None,
        'starting_role_verified': None,
        'injury_replacement_role_verified': None,
    }


def injury_screening(report):
    """Flag explicit negative fantasy injury statuses; never assert cleared."""
    if not isinstance(report, dict) or not report.get('status'):
        return {'injury_feed_status': None, 'injury_feed_source': None,
                'injury_feed_checked_at': None, 'injury_screening': 'unverified',
                'injury_screening_reason': 'No matched ESPN injury status'}
    status = report['status']
    flagged = status in ESPN_UNAVAILABLE_STATUSES
    return {'injury_feed_status': status,
            'injury_feed_source': report['source'],
            'injury_feed_checked_at': report['checked_at'],
            'injury_screening': 'flagged_unavailable' if flagged else 'requires_official_verification',
            'injury_screening_reason': (
                'ESPN fantasy feed lists an unavailable status; verify official report'
                if flagged else 'ESPN fantasy feed does not establish game-day availability')}



def injury_review_priority(candidate):
    """Prioritize manual verification without claiming official clearance."""
    status = str(candidate.get('injury_feed_status') or '').upper()
    if candidate.get('injury_screening') == 'flagged_unavailable':
        return 'blocked_by_espn_screen'
    if status in {'QUESTIONABLE', 'DOUBTFUL', 'GTD', 'DAY_TO_DAY'}:
        return 'high_injury_verification_priority'
    if not status or status in {'UNKNOWN', 'UNVERIFIED'}:
        return 'high_missing_status_verification_priority'
    return 'standard_official_verification_pending'


def build_provisional_shortlist(eligible, limit=10):
    """Keep evidence ranks unchanged; skip ESPN-flagged unavailable players.

    This is a review shortlist only, not an official injury clearance or
    published pickup recommendation. Consider the full eligible pool so
    excluded top-ranked players can be replaced fairly.
    """
    selected = []
    excluded = []
    for candidate in eligible:
        if candidate.get('next_opponent') is None:
            continue

        if candidate.get('injury_screening') == 'flagged_unavailable':
            if candidate.get('preliminary_waiver_rank', 10**9) <= limit:
                excluded.append({
                    'player_id': candidate['player_id'],
                    'name': candidate['name'],
                    'original_rank': candidate['preliminary_waiver_rank'],
                    'injury_feed_status': candidate.get('injury_feed_status'),
                    'reason': candidate.get('injury_screening_reason'),
                })
            continue
        if len(selected) < limit:
            selected.append({
                'player_id': candidate['player_id'],
                'name': candidate['name'],
                'team': candidate['team'],
                'position': candidate['position'],
                'next_opponent': candidate.get('next_opponent'),
                'matchup_week': candidate.get('matchup_week'),
                'matchup_location': candidate.get('matchup_location'),
                'defensive_matchup': candidate.get('defensive_matchup'),
                'original_rank': candidate['preliminary_waiver_rank'],
                'provisional_rank': len(selected) + 1,
                'role_usage_evidence': candidate.get('role_usage_evidence'),
                'teammate_injury_evidence': candidate.get('teammate_injury_evidence', []),
                'injury_opportunity': candidate.get('injury_opportunity'),
                'candidate_injury_opportunity_assessment': candidate.get(
                    'candidate_injury_opportunity_assessment'
                ),
                'waiver_evidence_score': candidate['waiver_evidence_score'],
                'average_rostered': candidate['average_rostered'],
                'injury_feed_status': candidate.get('injury_feed_status'),
                'injury_screening': candidate.get('injury_screening'),
                'injury_review_priority': injury_review_priority(candidate),
                'nflverse_injury_match': candidate.get('nflverse_injury_match'),
                'nflverse_practice_status': candidate.get('nflverse_practice_status'),
                'nflverse_practice_injury': candidate.get('nflverse_practice_injury'),
                'nflverse_game_status': candidate.get('nflverse_game_status'),
                'nflverse_report_injury': candidate.get('nflverse_report_injury'),
                'nflverse_source': candidate.get('nflverse_source'),
                'nflverse_retrieved_at': candidate.get('nflverse_retrieved_at'),
                'nflverse_report_updated_at': None,
                'nflverse_freshness': candidate.get('nflverse_freshness'),
                'injury_source_conflict_review': bool(
                    candidate.get('nflverse_game_status') and
                    candidate.get('injury_feed_status') and
                    candidate['nflverse_game_status'].strip().upper() !=
                    candidate['injury_feed_status'].strip().upper()),
                'injury_feed_source': candidate.get('injury_feed_source'),
                'injury_feed_checked_at': candidate.get('injury_feed_checked_at'),
                'official_game_status': None,
                'official_game_status_source': None,
                'official_game_status_checked_at': None,
                'starting_role_verified': None,
                'injury_opportunity_verified': None,
                'matchup_verified': None,
                'verification_status': 'official_injury_role_matchup_pending',
            })
        if len(selected) >= limit and candidate['preliminary_waiver_rank'] > limit:
            break
    return selected, excluded


def main():
    data = json.loads(SOURCE.read_text(encoding='utf-8'))
    players = data.get('player_lookup', {})
    opportunities = data.get('opportunity_volume', {})
    sleeper_matches = {}
    try:
        sleeper_matches = fetch_sleeper_player_matches(players)

        print(f'Sleeper identity verification: {len(sleeper_matches)} matched players')
    except Exception as error:
        print(f'Sleeper directory unavailable: {type(error).__name__}: {error}')            
    performances = data.get('recent_player_performance', {})
    red_zone = data.get('red_zone_opportunity', {})
    defensive_matchups = data.get('defensive_matchup', {})

    # Retain independently sourced ownership records.
    # Freshness validation still rejects expired platform data.
    existing_ownership = load_ownership()

    try:
        espn_ownership, injury_reports, checked_at = fetch_espn_ownership(players)
    except Exception as error:
        print(f'ESPN ownership unavailable: {type(error).__name__}: {error}')
        espn_ownership, injury_reports, checked_at = {}, {}, None

    ownership = {}
    for player_id in players:
        existing = existing_ownership.get(player_id, {})
        merged = {}

        if isinstance(existing, dict):
            for platform in ('yahoo', 'sleeper'):
                entry = existing.get(platform)
                if isinstance(entry, dict):
                    merged[platform] = entry

        espn_entry = espn_ownership.get(player_id, {}).get('espn')
        if espn_entry is not None:
            merged['espn'] = espn_entry

        if merged:
            ownership[player_id] = merged

    OWNERSHIP_SOURCE.write_text(json.dumps({
        'checked_at': checked_at,
        'source': 'Platform-specific verified ownership records',
        'players': ownership,
    }, indent=2) + '\n', encoding='utf-8')

    try:
        nflverse_reports, nflverse_metadata = fetch_nflverse_injuries(
            data['season'], data['target_week'])
        print('nflverse injury records for target week: ' +
              str(nflverse_metadata['week_record_count']))
    except Exception as error:
        print(f'nflverse injuries unavailable: {type(error).__name__}: {error}')
        nflverse_reports = {}
        nflverse_metadata = {
            'source': NFLVERSE_INJURIES_URL.format(season=int(data['season'])),
            'retrieved_at': None, 'report_updated_at': None,
            'freshness': 'unavailable', 'week_record_count': 0,
        }

    try:
        team_weeks, team_opponents, team_home_away, schedule_game_count = fetch_nfl_schedule(data['season'])
        print(
            f"NFL schedule loaded: {schedule_game_count} games, "
            f"{len(team_weeks)} teams."
        )
    except Exception as error:
        raise RuntimeError(
            f"NFL schedule verification failed: {error}"
        ) from error

    unknown_team_codes = sorted({
        team
        for player in players.values()
        if player.get('position') in {'QB', 'RB', 'WR', 'TE'}
        for team in [str(player.get('team') or '').strip().upper()]
        if ('LA' if team == 'LAR' else team) not in team_weeks
    })
    print(f"Unrecognized NFL schedule team codes: {unknown_team_codes}")
    candidates = []
    for player_id, player in players.items():
        position = player.get('position')
        if position not in {'QB', 'RB', 'WR', 'TE'}:
            continue
        games = opportunities.get(player_id, {}).get('games', [])
        current_games = [game for game in games
                         if int(game.get('season', 0)) == data['season']]
        current_games.sort(key=lambda game: int(game.get('week', 0)), reverse=True)
        if not current_games:
            continue
        latest_recorded_week = int(current_games[0].get('week', 0))
        latest_completed_week = int(data['target_week']) - 1

        team = str(player.get('team') or '').strip().upper()
        schedule_team = 'LA' if team == 'LAR' else team

        missed_scheduled_weeks = [
            week
            for week in range(latest_recorded_week + 1, latest_completed_week + 1)
            if week in team_weeks.get(schedule_team, set())
        ]

        if missed_scheduled_weeks:
            continue
        latest = float(current_games[0].get('opportunity_value') or 0)
        previous = [float(game.get('opportunity_value') or 0)
                    for game in current_games[1:4]]
        baseline = sum(previous) / len(previous) if previous else None
        change = round(latest - baseline, 2) if baseline is not None else None
        performance = performances.get(player_id, {})
        red_zone_data = red_zone.get(player_id, {})
        defensive_matchup = defensive_matchups.get(player_id, {})
        scheduled_opponent = team_opponents.get(schedule_team, {}).get(int(data['target_week']))
        matchup_matches_schedule = (
            defensive_matchup.get('opponent') == scheduled_opponent
            and defensive_matchup.get('position') == position
            and scheduled_opponent is not None
        )
        teammate_evidence = teammate_injury_evidence(
            player_id,
            team,
            position,
            players,
            injury_reports,
            nflverse_reports,
            opportunities,
            data['season'],
            data['target_week'],
        )
        injury_opportunity_assessment = classify_teammate_injury_opportunity(
            teammate_evidence,
            position,
        )
        candidate_injury_assessment = assess_candidate_injury_opportunity(
            current_games,
            position,
            teammate_evidence,
        )

        candidates.append({
            'player_id': player_id, 'name': player.get('name'),
            'team': player.get('team'), 'position': position,
            'sleeper_player_id': sleeper_matches.get(player_id),
            'next_opponent': team_opponents.get(schedule_team, {}).get(int(data['target_week'])),
            'matchup_week': int(data['target_week']),
            'matchup_location': team_home_away.get(schedule_team, {}).get(int(data['target_week'])),
            'defensive_matchup': defensive_matchup if matchup_matches_schedule else None,
            'latest_opportunity': latest,
            'previous_opportunity_average': (round(baseline, 2)
                                             if baseline is not None else None),
            'opportunity_change': change,
            'recent_average_ppr': performance.get('average_ppr'),
            'red_zone_score': red_zone_data.get('score'),
            'role_usage_evidence': usage_role_evidence(current_games, position),
            **ownership_summary(ownership.get(player_id, {})),
            'injury_opportunity': injury_opportunity_assessment,
            'candidate_injury_opportunity_assessment': candidate_injury_assessment,
            'teammate_injury_evidence': teammate_evidence,
            **injury_screening(injury_reports.get(player_id)),
            **nflverse_injury_evidence(player_id, player.get('team'),
                                       nflverse_reports, nflverse_metadata),
        })
    # Do not truncate before filtering: eligible players outside the first
    # 50 opportunity-growth records must remain eligible for consideration.
    eligible = rank_eligible_candidates(candidates)
    unverified = [c for c in candidates if c['ownership_eligible'] is None]
    above_cutoff = [c for c in candidates if c['ownership_eligible'] is False]
    print('VERIFIED OWNERSHIP SOURCE COVERAGE')
    for platform in VALID_PLATFORMS:
        count = sum(
            platform in c.get('ownership_sources', {})
            for c in candidates
        )
        print(f'{platform.upper()}: {count} candidates')

    three_source_count = sum(
        c.get('ownership_source_count') == 3
        for c in candidates
    )
    print(f'All three platforms verified: {three_source_count}')
    print(f'Eligible using available sources: {len(eligible)}')

            
    # Keep the ranked top 50, but also export editorial picks so their
    # verified ownership and evidence can appear on the website.
    # Never fabricate a roster percentage or score for an unmatched player.
    editorial_names = {'Tyler Higbee', 'C.J. Stroud'}
    # Export the complete eligible review pool, not just the highest 50.
    # Keep evidence ranks and provisional Top 10 unchanged. The website
    # continues to apply its own display limits; lower-ranked candidates
    # remain available for injury/trade/return research and diagnostics.
    review_pool = list(eligible)
    exported_ids = {c['player_id'] for c in review_pool}
    for candidate in candidates:
        if (candidate.get('name') in editorial_names
                and candidate['player_id'] not in exported_ids):
            review_pool.append(candidate)
            exported_ids.add(candidate['player_id'])
            print(
                f"EDITORIAL PLAYER: {candidate['name']} "
                f"ownership={candidate.get('average_rostered')} "
                f"eligible={candidate.get('ownership_eligible')} "
                f"score={candidate.get('waiver_evidence_score')}"
            )
    for name in editorial_names:
        if not any(c.get('name') == name for c in candidates):
            print(f'EDITORIAL PLAYER MISSING FROM SOURCE: {name}')
    provisional_top_10, excluded_top_10 = build_provisional_shortlist(eligible)
    result = {
        'season': data['season'],
        'target_week': data['target_week'],
        'status': 'preliminary_ownership_filtered_not_injury_verified',
        'ownership_cutoff': OWNERSHIP_CUTOFF,
        'ownership_cutoff_inclusive': True,
        'ownership_rule': 'available_verified_average',
        'ownership_minimum_sources': 1,
        'ranking_method': 'within_position_percentiles_fixed_missing_denominator',
        'ranking_weights': {
            'opportunity_change': 0.45,
            'recent_average_ppr': 0.35,
            'latest_opportunity': 0.20,
        },
        'missing_evidence_policy': 'zero_contribution_fixed_denominator',
        'cross_position_rank_status': 'preliminary_not_role_or_injury_adjusted',
        'role_evidence_policy': 'observed_last_three_games_only_no_official_starter_or_snap_share_inference',
        'injury_analysis_status': 'candidate_and_teammate_injury_evidence_collected_role_and_return_timetable_unverified',
        'injury_screening_source': 'ESPN fantasy player API injuryStatus (when provided)',
        'injury_screening_not_official_clearance': True,
        'nflverse_injury_metadata': nflverse_metadata,
        'nflverse_injury_policy': 'supplemental_unverified_freshness_never_official_clearance',
        'full_candidate_count': len(candidates),
        'eligible_candidate_count': len(eligible),
        'unverified_ownership_count': len(unverified),
        'above_cutoff_count': len(above_cutoff),
        'candidates': review_pool,
        'candidate_export_policy': 'all_ownership_eligible_plus_existing_editorial_records',
        'provisional_top_10_status': 'review_only_not_officially_verified_or_published',
        'provisional_verification_policy': 'ESPN statuses only prioritize review; official clearance, role, injury opportunity, and matchup remain unverified',
        'provisional_top_10': provisional_top_10,
        'excluded_from_original_top_10_by_espn_injury_screen': excluded_top_10,
    }
    
    result['last_updated'] = datetime.now(timezone.utc).isoformat()
    OUTPUT.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')

    # Preserve the first successful prediction snapshot for each week.
    # Never overwrite it with later information.
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    snapshot_path = SNAPSHOT_DIR / (
        f"waiver_{int(data['season'])}_week_{int(data['target_week']):02d}.json"
    )

    if snapshot_path.exists():
        print(f'Existing weekly snapshot preserved: {snapshot_path}')
    else:
        snapshot_path.write_text(
            json.dumps(result, indent=2) + '\n',
            encoding='utf-8'
        )
        print(f'Weekly prediction snapshot created: {snapshot_path}')

    print(f'Full opportunity candidate pool: {len(candidates)}')

    print(f'Players with verified ownership at or below {OWNERSHIP_CUTOFF}%: {len(eligible)}')
    print(f'Players with unverified ownership: {len(unverified)}')
    print(f'Players above {OWNERSHIP_CUTOFF}%: {len(above_cutoff)}')
    print(f'Eligible review candidates exported: {len(review_pool)}')
    print('Top 50 position counts: ' + ', '.join(
        f'{pos}={sum(c["position"] == pos for c in review_pool)}'
        for pos in ('QB', 'RB', 'WR', 'TE')))
    print('Top 10 position counts: ' + ', '.join(
        f'{pos}={sum(c["position"] == pos for c in review_pool[:10])}'
        for pos in ('QB', 'RB', 'WR', 'TE')))
    print('Provisional Top 10 with measured role usage: ' + str(sum(
        bool(c.get('role_usage_evidence', {}).get('usage_sample_games'))
        for c in provisional_top_10)))
    print('Injury-screened provisional Top 10: ' + str(len(provisional_top_10)))
    print('Original Top 10 flagged unavailable: ' + str(len(excluded_top_10)))
    print('Provisional Top 10 original ranks: ' + ', '.join(
        str(c['original_rank']) for c in provisional_top_10))
    print('Provisional Top 10 high-priority injury reviews: ' + str(sum(
        c['injury_review_priority'].startswith('high_') for c in provisional_top_10)))
    print('Provisional Top 10 questionable statuses: ' + str(sum(
        c['injury_feed_status'] == 'QUESTIONABLE' for c in provisional_top_10)))
    print('Top 50 ESPN injury flags: ' + str(sum(
        c['injury_screening'] == 'flagged_unavailable' for c in review_pool)))
    print('Top 50 missing ESPN injury status: ' + str(sum(
        c['injury_screening'] == 'unverified' for c in review_pool)))
    print('Provisional Top 10 nflverse ID/team matches: ' + str(sum(
        c['nflverse_injury_match'] == 'matched' for c in provisional_top_10)))
    print('Provisional Top 10 nflverse source conflicts to review: ' + str(sum(
        c['injury_source_conflict_review'] for c in provisional_top_10)))
    print('nflverse injury report freshness: ' + nflverse_metadata['freshness'])
    print('No final Top 10 published: official injuries, role and matchup evaluation remain pending.')



if __name__ == '__main__':
    main()
