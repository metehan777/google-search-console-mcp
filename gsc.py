import os
import gzip
import json
import xml.etree.ElementTree as ET
from typing import List, Dict, Any, Optional, Tuple, Callable
from datetime import datetime, timedelta

import requests
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow

# Sitemap XML namespace (used to find <loc> tags in both urlset and sitemapindex).
_SITEMAP_NS = {'sm': 'http://www.sitemaps.org/schemas/sitemap/0.9'}

# pageFetchState / verdict values that we treat as "broken" for the coverage report.
# Source: Google URL Inspection API reference. BLOCKED_ROBOTS_TXT may be intentional,
# but we surface it so the user can confirm.
BROKEN_FETCH_STATES = frozenset({
    'SOFT_404',
    'NOT_FOUND',
    'ACCESS_DENIED',
    'SERVER_ERROR',
    'BLOCKED_4XX',
    'INTERNAL_CRAWL_ERROR',
    'BLOCKED_ROBOTS_TXT',
})

# Path to token and credentials files
CREDENTIALS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'credentials.json')
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'token.json')

# OAuth2 scopes needed for Google Search Console
SCOPES = ['https://www.googleapis.com/auth/webmasters.readonly']

def get_service():
    """Get an authenticated service instance for Google Search Console API."""
    creds = None
    
    # Load existing token if available
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, 'r') as token:
            creds = Credentials.from_authorized_user_info(json.load(token), SCOPES)
    
    # If no valid credentials available, authenticate user
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    "credentials.json file not found. Please download it from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        
        # Save the credentials for future use
        with open(TOKEN_FILE, 'w') as token:
            token.write(creds.to_json())
    
    # Return the Search Console service
    return build('searchconsole', 'v1', credentials=creds)

def get_sites() -> List[Dict[str, Any]]:
    """Get a list of all sites in Google Search Console."""
    try:
        service = get_service()
        sites = service.sites().list().execute()
        
        return [
            {
                "url": site['siteUrl'],
                "permission_level": site.get('permissionLevel', 'UNKNOWN')
            }
            for site in sites.get('siteEntry', [])
        ]
    except Exception as e:
        return [{"error": str(e)}]

def get_search_performance(
    site_url: str,
    start_date: datetime,
    end_date: datetime,
    dimensions: List[str],
    filter_query: Optional[str] = None,
    filter_page: Optional[str] = None,
    filter_country: Optional[str] = None,
    filter_device: Optional[str] = None,
    row_limit: int = 1000
) -> Dict[str, Any]:
    """Get search performance data from Google Search Console."""
    try:
        service = get_service()
        
        # Build request body
        request_body = {
            'startDate': start_date.strftime('%Y-%m-%d'),
            'endDate': end_date.strftime('%Y-%m-%d'),
            'dimensions': dimensions,
            'rowLimit': row_limit,
            'dataState': 'ALL'  # Include all data (final and non-final)
        }
        
        # Add dimension filters if provided
        dimension_filter_groups = []
        
        if filter_query:
            dimension_filter_groups.append({
                'filters': [{
                    'dimension': 'query',
                    'operator': 'contains',
                    'expression': filter_query
                }]
            })
            
        if filter_page:
            dimension_filter_groups.append({
                'filters': [{
                    'dimension': 'page',
                    'operator': 'equals',
                    'expression': filter_page
                }]
            })
            
        if filter_country:
            dimension_filter_groups.append({
                'filters': [{
                    'dimension': 'country',
                    'operator': 'equals',
                    'expression': filter_country
                }]
            })
            
        if filter_device:
            dimension_filter_groups.append({
                'filters': [{
                    'dimension': 'device',
                    'operator': 'equals',
                    'expression': filter_device
                }]
            })
            
        if dimension_filter_groups:
            request_body['dimensionFilterGroups'] = dimension_filter_groups
        
        # Execute the request
        response = service.searchanalytics().query(
            siteUrl=site_url,
            body=request_body
        ).execute()
        
        # Process and format the response
        rows = response.get('rows', [])
        formatted_rows = []
        
        for row in rows:
            formatted_row = {
                'clicks': row.get('clicks', 0),
                'impressions': row.get('impressions', 0),
                'ctr': row.get('ctr', 0),
                'position': row.get('position', 0)
            }
            
            # Add dimension values
            dimensions_values = row.get('keys', [])
            for i, dimension in enumerate(dimensions):
                if i < len(dimensions_values):
                    formatted_row[dimension] = dimensions_values[i]
            
            formatted_rows.append(formatted_row)
        
        return {
            'rows': formatted_rows,
            'total_rows': len(formatted_rows),
            'date_range': {
                'start_date': start_date.strftime('%Y-%m-%d'),
                'end_date': end_date.strftime('%Y-%m-%d')
            },
            'dimensions': dimensions
        }
    except Exception as e:
        return {'error': str(e)}

def inspect_url(site_url: str, page_url: str) -> Dict[str, Any]:
    """Inspect a specific URL in Google Search Console."""
    try:
        service = get_service()
        
        # Build request body
        request_body = {
            'inspectionUrl': page_url,
            'siteUrl': site_url
        }
        
        # Execute the request
        response = service.urlInspection().index().inspect(body=request_body).execute()
        
        # Extract the relevant information
        inspection_result = response.get('inspectionResult', {})
        index_status = inspection_result.get('indexStatusResult', {})
        mobile_usability = inspection_result.get('mobileUsabilityResult', {})
        rich_results = inspection_result.get('richResultsResult', {})
        
        return {
            'page_url': page_url,
            'inspection_state': inspection_result.get('inspectionResultState', 'UNKNOWN'),
            'index_status': {
                'verdict': index_status.get('verdict', 'UNKNOWN'),
                'coverage_state': index_status.get('coverageState', 'UNKNOWN'),
                'last_crawl': index_status.get('lastCrawlTime', 'UNKNOWN'),
                'page_fetch': index_status.get('pageFetchState', 'UNKNOWN'),
                'indexing_state': index_status.get('indexingState', 'UNKNOWN'),
                'robots_txt_state': index_status.get('robotsTxtState', 'UNKNOWN'),
                'canonical_url': index_status.get('googleCanonical', page_url)
            },
            'mobile_usability': {
                'verdict': mobile_usability.get('verdict', 'UNKNOWN'),
                'issues': mobile_usability.get('issues', [])
            },
            'rich_results': {
                'verdict': rich_results.get('verdict', 'UNKNOWN'),
                'detected_items': rich_results.get('detectedItems', [])
            },
            'raw_response': response  # Include full response for reference
        }
    except Exception as e:
        return {'error': str(e)}

def _fetch_sitemap_urls(
    sitemap_url: str,
    remaining: int,
    errors: List[str],
) -> List[str]:
    """Fetch a sitemap XML and return its <loc> URLs. Recurses through
    sitemap indexes. Handles .gz transparently. Returns at most `remaining` URLs.

    Failures (network, SSL, parse) are appended to `errors` rather than
    silently swallowed — earlier versions swallowed errors and produced
    misleading "no URLs found" results on macOS Python (no CA bundle).
    """
    if remaining <= 0:
        return []
    try:
        # requests uses certifi out of the box, which is critical on macOS where
        # the stdlib's urllib.request can't find a CA bundle.
        resp = requests.get(
            sitemap_url,
            headers={'User-Agent': 'google-search-console-mcp/1.0'},
            timeout=20,
            allow_redirects=True,
        )
        resp.raise_for_status()
        content = resp.content
        if sitemap_url.endswith('.gz') and not resp.headers.get('Content-Encoding'):
            # requests auto-decodes Content-Encoding: gzip, but if a server
            # serves a .gz file as application/octet-stream we need to decode.
            content = gzip.decompress(content)
        root = ET.fromstring(content)
    except Exception as e:
        errors.append(f'{sitemap_url}: {type(e).__name__}: {e}')
        return []

    urls: List[str] = []
    # ElementTree tag names include the namespace, e.g. '{http://...}sitemapindex'.
    if root.tag.endswith('sitemapindex'):
        for sm in root.findall('sm:sitemap/sm:loc', _SITEMAP_NS):
            if sm.text and remaining > 0:
                nested = _fetch_sitemap_urls(sm.text.strip(), remaining, errors)
                urls.extend(nested)
                remaining -= len(nested)
                if remaining <= 0:
                    break
    else:
        for loc in root.findall('sm:url/sm:loc', _SITEMAP_NS):
            if loc.text and remaining > 0:
                urls.append(loc.text.strip())
                remaining -= 1
                if remaining <= 0:
                    break
    return urls


def _enumerate_site_urls(
    service: Any,
    site_url: str,
    max_urls: int,
) -> Tuple[List[str], Dict[str, Any]]:
    """Return a deduped list of URLs to inspect, sourced from the site's
    registered sitemaps. Also returns a sources-dict whose 'errors' key
    surfaces any per-sitemap fetch failures so callers see why a result is empty.
    """
    sitemaps_resp = service.sitemaps().list(siteUrl=site_url).execute()
    sitemap_paths = [
        s.get('path', '')
        for s in sitemaps_resp.get('sitemap', [])
        if s.get('path')
    ]

    seen: set = set()
    all_urls: List[str] = []
    errors: List[str] = []
    for sm_path in sitemap_paths:
        if len(all_urls) >= max_urls:
            break
        for u in _fetch_sitemap_urls(sm_path, max_urls - len(all_urls), errors):
            if u in seen:
                continue
            seen.add(u)
            all_urls.append(u)
            if len(all_urls) >= max_urls:
                break

    sources: Dict[str, Any] = {
        'sitemaps_listed': sitemap_paths,
        'urls_enumerated': len(all_urls),
    }
    if errors:
        sources['errors'] = errors
    return all_urls, sources


def get_coverage_issues(
    site_url: str,
    issue_filter: Optional[str] = None,
    start_date: datetime = None,
    end_date: datetime = None,
    max_urls: int = 100,
) -> Dict[str, Any]:
    """List URLs whose current Google-side fetch/index state indicates a problem
    (broken link, soft-404, server error, etc.).

    The public GSC API does not expose the Index Coverage report in bulk, so
    this function enumerates URLs from the site's registered sitemap(s) and
    runs the URL Inspection API against each. Each URL consumes one call from
    the URL Inspection quota (~2000/day by default).

    Args:
        site_url: GSC-registered site URL (e.g. "sc-domain:example.com").
        issue_filter: Optional pageFetchState to filter to (case-insensitive),
            e.g. "SOFT_404", "NOT_FOUND", "SERVER_ERROR".
        start_date, end_date: Unused; kept for backward compatibility. URL
            Inspection returns the URL's current state regardless of date range.
        max_urls: Hard cap on URLs to inspect (default 100). Protects the
            URL Inspection quota for large sites.

    Returns:
        Dict with broken_urls (list), issue_breakdown (counts by fetch state),
        checked_count, sources, and a quota note.
    """
    try:
        service = get_service()
        urls, source_info = _enumerate_site_urls(service, site_url, max_urls)

        if not urls:
            return {
                'broken_urls': [],
                'issue_breakdown': {},
                'checked_count': 0,
                'broken_count': 0,
                'site_url': site_url,
                'sources': source_info,
                'note': (
                    'No URLs enumerated. Register a sitemap in Search Console '
                    '(or verify get_sitemap_data returns paths) to populate this '
                    'report. The GSC public API has no bulk Index-Coverage endpoint, '
                    'so this tool relies on sitemaps as its URL source.'
                ),
            }

        filter_upper = (issue_filter or '').upper().strip() or None
        broken: List[Dict[str, Any]] = []
        breakdown: Dict[str, int] = {}

        for url in urls:
            insp = inspect_url(site_url, url)
            if 'error' in insp:
                # Skip individual failures (quota exhaustion, transient errors)
                # rather than aborting the whole report.
                continue
            idx = insp.get('index_status', {})
            fetch_state = idx.get('page_fetch', 'UNKNOWN')
            verdict = idx.get('verdict', 'UNKNOWN')

            if fetch_state not in BROKEN_FETCH_STATES and verdict != 'FAIL':
                continue
            if filter_upper and fetch_state != filter_upper:
                continue

            broken.append({
                'url': url,
                'page_fetch_state': fetch_state,
                'coverage_state': idx.get('coverage_state', 'UNKNOWN'),
                'verdict': verdict,
                'last_crawl': idx.get('last_crawl', 'UNKNOWN'),
                'indexing_state': idx.get('indexing_state', 'UNKNOWN'),
                'robots_txt_state': idx.get('robots_txt_state', 'UNKNOWN'),
            })
            breakdown[fetch_state] = breakdown.get(fetch_state, 0) + 1

        return {
            'broken_urls': broken,
            'issue_breakdown': breakdown,
            'checked_count': len(urls),
            'broken_count': len(broken),
            'site_url': site_url,
            'sources': source_info,
            'quota_note': (
                f'Consumed ~{len(urls)} URL Inspection API calls '
                f'(daily quota is ~2000).'
            ),
        }
    except Exception as e:
        return {'error': str(e)}

def get_sitemaps(site_url: str) -> List[Dict[str, Any]]:
    """Get information about sitemaps in Google Search Console."""
    try:
        service = get_service()
        
        # Get list of sitemaps
        sitemaps_response = service.sitemaps().list(siteUrl=site_url).execute()
        
        formatted_sitemaps = []
        for sitemap in sitemaps_response.get('sitemap', []):
            # Get more detailed information about each sitemap
            sitemap_url = sitemap.get('path', '')
            
            if sitemap_url:
                try:
                    detail_response = service.sitemaps().get(
                        siteUrl=site_url,
                        feedpath=sitemap_url
                    ).execute()
                    
                    formatted_sitemaps.append({
                        'url': sitemap_url,
                        'status': detail_response.get('contents', [{}])[0].get('type', 'UNKNOWN'),
                        'last_downloaded': detail_response.get('lastDownloaded', 'UNKNOWN'),
                        'warnings': detail_response.get('warnings', 0),
                        'errors': detail_response.get('errors', 0),
                        'contents': [{
                            'type': content.get('type', 'UNKNOWN'),
                            'submitted': content.get('submitted', 0),
                            'indexed': content.get('indexed', 0)
                        } for content in detail_response.get('contents', [])]
                    })
                except:
                    # If detailed info fails, include basic info
                    formatted_sitemaps.append({
                        'url': sitemap_url,
                        'status': sitemap.get('lastSubmitted', 'UNKNOWN'),
                        'warnings': sitemap.get('warnings', 0),
                        'errors': sitemap.get('errors', 0)
                    })
        
        return formatted_sitemaps
    except Exception as e:
        return [{'error': str(e)}]

def submit_url_for_indexing(site_url: str, page_url: str) -> Dict[str, Any]:
    """Inspect a URL's current indexing status.

    The Google Search Console API does NOT expose a "submit for indexing"
    endpoint for general URLs. The separate Google Indexing API exists but
    is restricted to JobPosting and BroadcastEvent structured-data pages and
    requires a different OAuth scope. For all other URLs, the only way to
    trigger a recrawl is the "Request indexing" button in the Search Console
    web UI.

    To avoid silently lying to callers, this function does NOT pretend to
    submit anything. It returns the URL's current inspection state plus an
    explicit `not_supported` flag so calling code can route the user to the
    web UI.
    """
    try:
        inspection_result = inspect_url(site_url, page_url)
        index_status = inspection_result.get('index_status', {})

        return {
            'not_supported': True,
            'url': page_url,
            'site': site_url,
            'current_verdict': index_status.get('verdict', 'UNKNOWN'),
            'current_coverage_state': index_status.get('coverage_state', 'UNKNOWN'),
            'last_crawl': index_status.get('last_crawl', 'UNKNOWN'),
            'error': (
                'URL submission is not supported by the Google Search Console API. '
                'Use the "Request indexing" button in the Search Console web UI '
                'instead: https://search.google.com/search-console'
            ),
        }
    except Exception as e:
        return {'error': str(e)}

def check_indexing_status(site_url: str, page_url: str) -> Dict[str, Any]:
    """Check the indexing status of a URL."""
    try:
        # This just wraps the inspect_url function with a more focused response
        inspection_result = inspect_url(site_url, page_url)
        
        index_status = inspection_result.get('index_status', {})
        
        return {
            'url': page_url,
            'is_indexed': index_status.get('verdict') == 'PASS',
            'status': index_status.get('coverageState', 'UNKNOWN'),
            'last_crawl': index_status.get('lastCrawlTime', 'UNKNOWN'),
            'canonical_url': index_status.get('googleCanonical', page_url),
            'robots_txt_state': index_status.get('robotsTxtState', 'UNKNOWN'),
            'indexing_state': index_status.get('indexingState', 'UNKNOWN'),
            'page_fetch': index_status.get('pageFetchState', 'UNKNOWN')
        }
    except Exception as e:
        return {'error': str(e)}

def get_site_performance_summary(site_url: str, period_days: int = 28) -> Dict[str, Any]:
    """Get an overall performance summary for a site."""
    try:
        service = get_service()
        
        # Calculate date ranges
        end_date = datetime.now() - timedelta(days=1)
        start_date = end_date - timedelta(days=period_days)
        
        # Previous period for comparison
        previous_end_date = start_date - timedelta(days=1)
        previous_start_date = previous_end_date - timedelta(days=period_days)
        
        # Get current period data
        current_request = {
            'startDate': start_date.strftime('%Y-%m-%d'),
            'endDate': end_date.strftime('%Y-%m-%d'),
            'dimensions': ['date'],
            'rowLimit': period_days,
            'dataState': 'ALL'
        }
        
        current_response = service.searchanalytics().query(
            siteUrl=site_url,
            body=current_request
        ).execute()
        
        # Get previous period data
        previous_request = {
            'startDate': previous_start_date.strftime('%Y-%m-%d'),
            'endDate': previous_end_date.strftime('%Y-%m-%d'),
            'dimensions': ['date'],
            'rowLimit': period_days,
            'dataState': 'ALL'
        }
        
        previous_response = service.searchanalytics().query(
            siteUrl=site_url,
            body=previous_request
        ).execute()
        
        # Calculate totals for current period
        current_totals = {
            'clicks': sum(row.get('clicks', 0) for row in current_response.get('rows', [])),
            'impressions': sum(row.get('impressions', 0) for row in current_response.get('rows', [])),
            'ctr': sum(row.get('clicks', 0) for row in current_response.get('rows', [])) / 
                   sum(row.get('impressions', 0) for row in current_response.get('rows', []))
                   if sum(row.get('impressions', 0) for row in current_response.get('rows', [])) > 0 else 0,
            'position': sum(row.get('position', 0) * row.get('impressions', 0) 
                          for row in current_response.get('rows', [])) /
                       sum(row.get('impressions', 0) for row in current_response.get('rows', []))
                       if sum(row.get('impressions', 0) for row in current_response.get('rows', [])) > 0 else 0
        }
        
        # Calculate totals for previous period
        previous_totals = {
            'clicks': sum(row.get('clicks', 0) for row in previous_response.get('rows', [])),
            'impressions': sum(row.get('impressions', 0) for row in previous_response.get('rows', [])),
            'ctr': sum(row.get('clicks', 0) for row in previous_response.get('rows', [])) / 
                   sum(row.get('impressions', 0) for row in previous_response.get('rows', []))
                   if sum(row.get('impressions', 0) for row in previous_response.get('rows', [])) > 0 else 0,
            'position': sum(row.get('position', 0) * row.get('impressions', 0) 
                          for row in previous_response.get('rows', [])) /
                       sum(row.get('impressions', 0) for row in previous_response.get('rows', []))
                       if sum(row.get('impressions', 0) for row in previous_response.get('rows', [])) > 0 else 0
        }
        
        # Calculate changes
        changes = {
            'clicks_change': ((current_totals['clicks'] - previous_totals['clicks']) / 
                             previous_totals['clicks'] * 100) if previous_totals['clicks'] > 0 else 0,
            'impressions_change': ((current_totals['impressions'] - previous_totals['impressions']) / 
                                  previous_totals['impressions'] * 100) if previous_totals['impressions'] > 0 else 0,
            'ctr_change': ((current_totals['ctr'] - previous_totals['ctr']) / 
                          previous_totals['ctr'] * 100) if previous_totals['ctr'] > 0 else 0,
            'position_change': (previous_totals['position'] - current_totals['position'])
        }
        
        # Format daily data for charts
        daily_data = [
            {
                'date': row.get('keys', [''])[0],
                'clicks': row.get('clicks', 0),
                'impressions': row.get('impressions', 0),
                'ctr': row.get('ctr', 0),
                'position': row.get('position', 0)
            }
            for row in current_response.get('rows', [])
        ]
        
        return {
            'site_url': site_url,
            'period': f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}",
            'days': period_days,
            'totals': current_totals,
            'previous_period': f"{previous_start_date.strftime('%Y-%m-%d')} to {previous_end_date.strftime('%Y-%m-%d')}",
            'previous_totals': previous_totals,
            'changes': changes,
            'daily_data': daily_data
        }
    except Exception as e:
        return {'error': str(e)}

def get_mobile_usability_issues(
    site_url: str,
    issue_filter: Optional[str] = None,
    start_date: datetime = None,
    end_date: datetime = None,
    max_urls: int = 100,
) -> Dict[str, Any]:
    """List URLs with mobile-usability issues per the URL Inspection API.

    The public GSC API does not expose the Mobile Usability report in bulk
    (and as of 2024 the Mobile Usability report was deprecated in the web UI
    as well). This function enumerates URLs from registered sitemaps and runs
    URL Inspection on each, returning URLs whose mobileUsabilityResult verdict
    is not PASS.

    Args:
        site_url: GSC-registered site URL.
        issue_filter: Optional substring filter (case-insensitive) applied to
            the inspection's mobile issue messages.
        start_date, end_date: Unused; kept for backward compatibility.
        max_urls: Hard cap on URLs to inspect (default 100).

    Returns:
        Dict with mobile_issue_urls, issue_breakdown, checked_count, sources.
    """
    try:
        service = get_service()
        urls, source_info = _enumerate_site_urls(service, site_url, max_urls)

        if not urls:
            return {
                'mobile_issue_urls': [],
                'issue_breakdown': {},
                'checked_count': 0,
                'site_url': site_url,
                'sources': source_info,
                'note': (
                    'No URLs enumerated. Register a sitemap in Search Console '
                    'to populate this report.'
                ),
            }

        filter_lower = (issue_filter or '').lower().strip() or None
        flagged: List[Dict[str, Any]] = []
        breakdown: Dict[str, int] = {}

        for url in urls:
            insp = inspect_url(site_url, url)
            if 'error' in insp:
                continue
            mob = insp.get('mobile_usability', {})
            verdict = mob.get('verdict', 'UNKNOWN')
            issues = mob.get('issues', []) or []

            if verdict == 'PASS' or verdict == 'UNKNOWN':
                continue

            issue_types = [i.get('issueType', 'UNKNOWN') for i in issues]
            messages = [i.get('message', '') for i in issues]

            if filter_lower and not any(filter_lower in m.lower() for m in messages):
                continue

            flagged.append({
                'url': url,
                'verdict': verdict,
                'issues': issues,
            })
            for it in issue_types:
                breakdown[it] = breakdown.get(it, 0) + 1

        return {
            'mobile_issue_urls': flagged,
            'issue_breakdown': breakdown,
            'checked_count': len(urls),
            'flagged_count': len(flagged),
            'site_url': site_url,
            'sources': source_info,
            'quota_note': (
                f'Consumed ~{len(urls)} URL Inspection API calls '
                f'(daily quota is ~2000).'
            ),
            'deprecation_note': (
                'Note: The Mobile Usability report was deprecated by Google in '
                'December 2023. Modern audits should use Lighthouse or '
                'PageSpeed Insights instead.'
            ),
        }
    except Exception as e:
        return {'error': str(e)}

def get_indexed_urls(
    site_url: str,
    filter_type: Optional[str] = None,
    start_date: datetime = None,
    end_date: datetime = None,
    max_urls: int = 100,
) -> Dict[str, Any]:
    """List URLs from the site's sitemaps with their current indexing state.

    The public GSC API does not expose an "indexed URLs" listing. This function
    enumerates URLs from registered sitemaps and runs URL Inspection on each,
    grouping them by indexing verdict.

    Args:
        site_url: GSC-registered site URL.
        filter_type: One of "ALL" (default), "INDEXED" (verdict PASS), or
            "NOT_INDEXED" (verdict FAIL or NEUTRAL). Case-insensitive.
        start_date, end_date: Unused; kept for backward compatibility.
        max_urls: Hard cap on URLs to inspect (default 100).

    Returns:
        Dict with urls (list of {url, verdict, coverage_state}), counts,
        and sources.
    """
    try:
        service = get_service()
        urls, source_info = _enumerate_site_urls(service, site_url, max_urls)

        if not urls:
            return {
                'urls': [],
                'count': 0,
                'site_url': site_url,
                'sources': source_info,
                'filter': (filter_type or 'ALL').upper(),
                'note': (
                    'No URLs enumerated. Register a sitemap in Search Console '
                    'to populate this report.'
                ),
            }

        ft = (filter_type or 'ALL').upper().strip()
        if ft not in ('ALL', 'INDEXED', 'NOT_INDEXED'):
            return {'error': f'filter_type must be ALL, INDEXED, or NOT_INDEXED (got {filter_type!r})'}

        results: List[Dict[str, Any]] = []
        verdict_breakdown: Dict[str, int] = {}

        for url in urls:
            insp = inspect_url(site_url, url)
            if 'error' in insp:
                continue
            idx = insp.get('index_status', {})
            verdict = idx.get('verdict', 'UNKNOWN')

            is_indexed = verdict == 'PASS'
            if ft == 'INDEXED' and not is_indexed:
                continue
            if ft == 'NOT_INDEXED' and is_indexed:
                continue

            results.append({
                'url': url,
                'verdict': verdict,
                'coverage_state': idx.get('coverage_state', 'UNKNOWN'),
                'last_crawl': idx.get('last_crawl', 'UNKNOWN'),
                'indexing_state': idx.get('indexing_state', 'UNKNOWN'),
            })
            verdict_breakdown[verdict] = verdict_breakdown.get(verdict, 0) + 1

        return {
            'urls': results,
            'count': len(results),
            'checked_count': len(urls),
            'verdict_breakdown': verdict_breakdown,
            'site_url': site_url,
            'sources': source_info,
            'filter': ft,
            'quota_note': (
                f'Consumed ~{len(urls)} URL Inspection API calls '
                f'(daily quota is ~2000).'
            ),
        }
    except Exception as e:
        return {'error': str(e)}