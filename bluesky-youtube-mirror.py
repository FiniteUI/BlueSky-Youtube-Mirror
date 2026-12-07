import os
import sys
import textwrap
import time
from datetime import UTC, datetime, timedelta

import requests
from dotenv import load_dotenv
from pyyoutube import Api

from bluesky import BlueSky
from get_community_post_screenshot import get_community_post_screenshot
from get_youtube_channel_videos import get_all_channel_videos
from get_youtube_community_posts import get_youtube_community_posts
from get_youtube_embed_details import get_youtube_embed_details
from registry_file import RegistryFile

DISPLAY_NAME_LENGTH = 64
DESCRIPTION_LENGTH = 256
NAME_SUFFIX = ' (YouTube Mirror)'
PROCESS_INTERVAL = 300
PROFILE_UPDATE_INTERVAL = 86400
DO_NOT_POST = False
KEY_CACHE_COUNT = 50
BLUESKY_POST_LENGTH = 300
POST_SUFFIX = '(View Post)'
LIVE_CHECK_INTERVAL = 900
LAST_LIVE_URL = None


def get_channel_details(youtube_api, channel_id):
    print(f'Loading details for channel [{channel_id}]...')
    channel = youtube_api.get_channel_info(channel_id=CHANNEL_ID)
    channel_details = {
        'name': channel.items[0].snippet.title,
        'description': channel.items[0].snippet.description,
        'profile_picture': channel.items[0].snippet.thumbnails.default.url,
        'banner': channel.items[0].brandingSettings.image.bannerExternalUrl,
        'handle': channel.items[0].snippet.customUrl,
        'uploads_playlist': channel.items[0].contentDetails.relatedPlaylists.uploads,
        'url': f'https://www.youtube.com/{channel.items[0].snippet.customUrl}',
    }
    return channel_details


def get_channel_live(youtube_api, channel_id):
    live_url = None

    activities = youtube_api.search(channel_id=channel_id, search_type='video', event_type='live')
    if len(activities.items) > 0:
        live_video_id = activities.items[0].id.videoId
        live_url = f'https://www.youtube.com/watch?v={live_video_id}'

    return live_url


def update_profile(bluesky_client, channel_details):
    # grab images
    print(f'Downloading profile picture from url [{channel_details["profile_picture"]}]...')
    avatar = requests.get(channel_details['profile_picture']).content
    print(f'Downloading banner from url [{channel_details["banner"]}]...')
    banner = requests.get(channel_details['banner']).content

    # profile display name
    length = DISPLAY_NAME_LENGTH - len(NAME_SUFFIX)
    channel_name = textwrap.shorten(channel_details['name'], width=length, placeholder='...', replace_whitespace=True)
    channel_name = f'{channel_name}{NAME_SUFFIX}'
    print(f'Generated name: {channel_name}')

    # generate bluesky friendly description
    description = textwrap.shorten(channel_details['description'], width=DESCRIPTION_LENGTH, placeholder='...', replace_whitespace=True)
    description = description.replace(',...', '....')
    print(f'Generated description: {description}')

    print('Updating BlueSky profile...')
    bluesky_client.update_profile(channel_name, description, avatar, banner, links=[(channel_details['url'], channel_details['name'])])


def generate_pinned_post(bluesky_client, channel_url, channel_name):
    post_text = f'This account is an unofficial automated mirror of the {channel_name} Youtube channel maintained by @{ACCOUNT_OWNER}. This account is not affiliated with {channel_name} in any way. Please support {channel_name} at the link below.'
    print(f'Sending pinned post: {post_text}')
    post_uid = bluesky_client.post(contents=post_text, link_embed=channel_url, mentions=[ACCOUNT_OWNER])
    bluesky_client.pin_post(post_uid)


def add_key_to_cache(registry: RegistryFile, key: str):
    # add a key to the key_cache registry value
    # this is a queue with a length limit of KEY_CACHE_COUNT
    # if the limit is reached, the oldest item is removed

    key_cache = registry.getValue('key_cache')
    if key_cache is None:
        key_cache = key
    else:
        key_cache = key_cache.split(';')
        key_cache.insert(0, key)

        if len(key_cache) > KEY_CACHE_COUNT:
            key_cache.pop()

        key_cache = ';'.join(key_cache)

    registry.setValue('key_cache', key_cache)


def check_if_key_in_cache(registry: RegistryFile, key: str):
    # check if a key is in the cache
    key_cache = registry.getValue('key_cache')
    if key_cache is None:
        return False

    key_cache = key_cache.split(';')
    return key in key_cache


def run_live_check(youtube_api, bluesky_client):
    global LAST_LIVE_URL

    # check if enough time has passed
    # youtube api has a search query quota of 100 / day
    # so we only check this every 15 minutes
    last_live_check = registry.getValue('last_live_check', None)
    if last_live_check is None:
        last_live_check = datetime.now(UTC)
        registry.setValue('last_live_check', last_live_check.isoformat())
    else:
        last_live_check = datetime.fromisoformat(last_live_check)

    print(f'Last live check: {last_live_check}')
    if datetime.now(UTC) - last_live_check < timedelta(seconds=LIVE_CHECK_INTERVAL):
        return

    # update live status
    print('Checking live status...')

    try:
        live_url = get_channel_live(youtube_api, CHANNEL_ID)
    except Exception as e:
        print('Failed to run YouTube search:')
        print(e)
        return
    finally:
        registry.setValue('last_live_check', datetime.now(UTC).isoformat())

    if live_url is not None:
        if LAST_LIVE_URL is None:
            # update status to live
            print('Starting live status...')
            bluesky_client.go_live(live_link=live_url, duration_minutes=60)
    else:
        if LAST_LIVE_URL is not None:
            print('Ending live status...')
            bluesky_client.end_live()

    LAST_LIVE_URL = live_url


def run_profile_update(bluesky_client, channel_details):
    # update profile
    last_profile_update = registry.getValue('last_profile_update', None)
    if last_profile_update is None:
        last_profile_update = datetime.now(UTC)
        registry.setValue('last_profile_update', datetime.now(UTC))
    else:
        last_profile_update = datetime.fromisoformat(last_profile_update)
    if datetime.now(UTC) - last_profile_update > timedelta(seconds=PROFILE_UPDATE_INTERVAL):
        if not DO_NOT_UPDATE_PROFILE:
            update_profile(bluesky_client, channel_details)
        registry.setValue('last_profile_update', datetime.now(UTC))


def get_channel_updates(channel_details, last_process):
    # return a list of posts, videos, and shorts since the last_process

    raw_channel_updates = []
    print('Loading channel videos...')
    channel_videos = get_all_channel_videos(channel_details['handle'], cutoff=last_process)
    print(f'{len(channel_videos)} channel videos loaded...')
    raw_channel_updates.extend(channel_videos)

    print('Loading channel community posts...')
    posts = get_youtube_community_posts(channel_details['handle'], cutoff=last_process)
    print(f'{len(posts)} channel community posts loaded...')
    raw_channel_updates.extend(posts)

    del channel_videos
    del posts

    # make sure items are newer than the last process time
    # also check if they're in the id cache, as the timestamps are not always consistent and exact
    channel_updates = []
    for u in raw_channel_updates:
        if not u['timestamp'] or u['timestamp'] > last_process:
            if IGNORE_CACHE or not check_if_key_in_cache(registry, u['id']):
                channel_updates.append({'timestamp': u['timestamp'], 'type': u['type'], 'item': u, 'id': u['id']})
            else:
                print(f'Update {u["id"]} ({u["type"]}) already exists in key cache. Skipping...')
        else:
            print(f'Update {u["id"]} ({u["type"]} - {u["timestamp"]}) is before last process timestamp ({last_process}). Skipping...')

    channel_updates = sorted(channel_updates, key=lambda d: d['timestamp'])

    return channel_updates


def run_post_check(channel_details, last_process, bluesky_client):
    channel_updates = get_channel_updates(channel_details, last_process)
    print(f'{len(channel_updates)} channel updates found to post...')
    if channel_updates:
        for c in channel_updates:
            print(f'Generating post for update [{c}]...')

            contents = ''
            images = None
            link_embed = None
            manual_links = None

            embed_title = None
            embed_description = None
            embed_image_url = None

            if c['type'] == 'video':
                link_embed = f'https://www.youtube.com/watch?v={c["item"]["id"]}'
            elif c['type'] == 'short':
                link_embed = f'https://www.youtube.com/shorts/{c["item"]["id"]}'
            else:
                if c['item']['attachments'] is None:
                    print(f'Generating screenshot for community post: {c["id"]}...')
                    images = [get_community_post_screenshot(c['item']['post_url'], timeout=SCREENSHOT_TIMEOUT)]
                    contents = c['item']['post_url']
                else:
                    if c['item']['attachments'][0]['type'] == 'video':
                        contents = c['item']['post_text']
                        link_embed = c['attachments'][0]['url']

                        # also link to post
                        # shorten the text if need be
                        if len(contents) + 1 + len(POST_SUFFIX) > BLUESKY_POST_LENGTH:
                            contents = contents[0 : 300 - len(POST_SUFFIX) - 1 - 3] + '...'
                        contents += POST_SUFFIX

                        # link text, link url
                        manual_links = [('View Post', c['item']['post_url'])]

                    else:
                        print(f'Generating screenshot for community post: {c["id"]}...')
                        images = [get_community_post_screenshot(c['item']['post_url'], timeout=SCREENSHOT_TIMEOUT)]
                        contents = c['item']['post_url']

            if c['type'] in ('video', 'short'):
                embed_title, embed_description, embed_image_url = get_youtube_embed_details(link_embed)

            # post
            print(
                f'Data for post {c["id"]}: Content-[{contents}], Embed-[{link_embed}], Title-[{embed_title}, Description-[{embed_description}], Manual Links-[{manual_links}], Image-[{embed_image_url}]'
            )
            if not DO_NOT_POST:
                print(f'Posting update {c["id"]}...')
                bluesky_client.post(
                    contents=contents,
                    link_embed=link_embed,
                    images=images,
                    embed_title=embed_title,
                    embed_description=embed_description,
                    embed_image_link=embed_image_url,
                    manual_links=manual_links,
                )

            add_key_to_cache(registry, c['id'])


print('Process initializing...')

# load configuration
load_dotenv()
YOUTUBE_API_KEY = os.getenv('YOUTUBE_API_KEY')
CHANNEL_ID = os.getenv('CHANNEL_ID')
BLUESKY_ACCOUNT = os.getenv('BLUESKY_ACCOUNT')
BLUESKY_APP_PASSWORD = os.getenv('BLUESKY_APP_PASSWORD')
ACCOUNT_OWNER = os.getenv('ACCOUNT_OWNER')

valid = True
if not YOUTUBE_API_KEY:
    print('ERROR: Missing environment variable YOUTUBE_API_KEY.')
    valid = False
if not CHANNEL_ID:
    print('ERROR: Missing environment variable CHANNEL_ID.')
    valid = False
if not BLUESKY_ACCOUNT:
    print('ERROR: Missing environment variable BLUESKY_ACCOUNT.')
    valid = False
if not BLUESKY_APP_PASSWORD:
    print('ERROR: Missing environment variable BLUESKY_APP_PASSWORD.')
    valid = False
if not ACCOUNT_OWNER:
    print('ERROR: Missing environment variable ACCOUNT_OWNER.')
    valid = False

if not valid:
    print('Invalid configuration. Exiting...')
    sys.exit()

DO_NOT_POST = False
if str(os.getenv('DO_NOT_POST')).lower() == 'true' or str(os.getenv('DO_NOT_POST')).lower() == '1':
    DO_NOT_POST = True
if DO_NOT_POST:
    print('---PROGRAM RUNNING IN TEST MODE---')
else:
    print('---PROGRAM RUNNING IN LIVE MODE---')

DO_NOT_UPDATE_PROFILE = False
if str(os.getenv('DO_NOT_UPDATE_PROFILE')).lower() == 'true' or str(os.getenv('DO_NOT_UPDATE_PROFILE')).lower() == '1':
    DO_NOT_UPDATE_PROFILE = True

DO_NOT_USE_SESSION = False
if str(os.getenv('DO_NOT_USE_SESSION')).lower() == 'true' or str(os.getenv('DO_NOT_USE_SESSION')).lower() == '1':
    DO_NOT_USE_SESSION = True

IGNORE_CACHE = False
if str(os.getenv('IGNORE_CACHE')).lower() == 'true' or str(os.getenv('IGNORE_CACHE')).lower() == '1':
    IGNORE_CACHE = True

SCREENSHOT_TIMEOUT = os.getenv('SCREENSHOT_TIMEOUT')
if SCREENSHOT_TIMEOUT:
    SCREENSHOT_TIMEOUT = int(SCREENSHOT_TIMEOUT)

# load registry file
# this is for storing data between runs
registry = RegistryFile()

# load youtube api
youtube_api = Api(api_key=YOUTUBE_API_KEY)

# login to Bluesky
logged_in = False
session = registry.getValue('bluesky_session_string', None)
if not DO_NOT_USE_SESSION and session is not None:
    bsky = BlueSky(BLUESKY_ACCOUNT, BLUESKY_APP_PASSWORD, session)

    print('Logging into BlueSky with session...')
    bsky.login()

    if not bsky.logged_in:
        print('Failed to log in to BlueSky. Trying again without session...')
    else:
        logged_in = True

if not logged_in:
    print('Logging into BlueSky with app password...')
    bsky = BlueSky(BLUESKY_ACCOUNT, BLUESKY_APP_PASSWORD, session=None)
    bsky.login()

    if not bsky.logged_in:
        print('Failed to log in to BlueSky. Exiting...')
        sys.exit()

# update session string
registry.setValue('bluesky_session_string', bsky.session)

initialized = registry.getValue('initialized', False)
if not initialized:
    # get channel information
    channel_details = get_channel_details(youtube_api, CHANNEL_ID)
    print(channel_details)

    # update profile
    if not DO_NOT_UPDATE_PROFILE:
        update_profile(bsky, channel_details)

    # make pinned post
    if not DO_NOT_POST:
        generate_pinned_post(bsky, channel_details['url'], channel_details['name'])

    registry.setValue('initialized', True)

# now run update process
while True:
    print('Processing...')

    # get last process
    # first try override env, then get it from the registry
    last_process = os.getenv('LAST_PROCESS_OVERRIDE', registry.getValue('last_process', None))
    if last_process is None:
        last_process = datetime.now(UTC)
    else:
        last_process = datetime.fromisoformat(last_process)
    # update last run time
    registry.setValue('last_process', datetime.now(UTC))
    print(f'Last process: {last_process}')
    last_process += timedelta(hours=-1)
    print(f'Update cutoff timestamp: {last_process}')

    # grab data
    print('Grabbing channel data...')
    channel_details = get_channel_details(youtube_api, CHANNEL_ID)
    print(channel_details)

    # update profile
    run_profile_update(bsky, channel_details)

    # check live status
    run_live_check(youtube_api, bsky)

    # check for new posts
    run_post_check(channel_details, last_process, bsky)

    # update session string
    registry.setValue('bluesky_session_string', bsky.session)

    print(f'Processing complete. Waiting for {PROCESS_INTERVAL} seconds...')
    time.sleep(PROCESS_INTERVAL)
