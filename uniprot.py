import time
import requests
import httpx
from datetime import datetime
import config

def fetch_taxonomy(taxonomy_name):
    base_url = "https://rest.uniprot.org/taxonomy/search"
    params = {
        "query": taxonomy_name,
        "format": "json",
        "size": 500
    }
    data = requests_get(base_url, params)
    if data:
        for taxo in data:
            if taxonomy_name.isdigit():
                if taxo['taxonId'] == int(taxonomy_name):
                    return {
                        "scientific_name": taxo.get('scientificName'),
                        "taxid": taxo.get('taxonId'),
                        "rank": taxo.get('rank')
                    }
            if taxo['scientificName'].lower() == taxonomy_name.lower():
                return {
                    "scientific_name": taxo.get('scientificName'),
                    "taxid": taxo.get('taxonId'),
                    "rank": taxo.get('rank')
                }
    
    raise ValueError(f"Taxonomy name '{taxonomy_name}' not found.")

def fetch_uniprot_data(protein_name, taxid=None, min_length=None, max_length=None):
    protein_name = protein_name.replace(" ", "+")
    base_url = "https://rest.uniprot.org/uniprotkb/stream"
    query_parts = [f"protein_name:{protein_name}"]
    
    if taxid is not None:
        query_parts.append(f"taxonomy_id:{taxid}")
    if min_length is not None and max_length is not None:
        query_parts.append(f"length:[{min_length} TO {max_length}]")
    elif min_length is not None:
        query_parts.append(f"length:[{min_length} TO *]")
    elif max_length is not None:
        query_parts.append(f"length:[* TO {max_length}]")
    
    query = " AND ".join(query_parts)
    params = {
        "query": query,
        "format": "json",
        # 'sequence' is required: the pipeline FASTA is built from sequence.value
        "fields": "accession,id,protein_name,organism_name,organism_id,gene_names,length,sequence,xref_embl,xref_refseq",
    }
    
    results = requests_get(base_url, params)
    if results:
        # Restructure data to use sequence_length like NCBI
        for protein in results:
            # Add sequence_length field from the existing sequence structure
            if 'sequence' in protein and 'length' in protein['sequence']:
                protein['sequence_length'] = protein['sequence']['length']
            elif 'length' in protein:
                # If length is directly in protein (from API fields)
                protein['sequence_length'] = protein['length']
            else:
                protein['sequence_length'] = 0
        return results
    return []

def fetch_rank(taxid, selected_rank):
    url = f"https://rest.uniprot.org/taxonomy/search?query=(tax_id:{taxid})&format=json"
    try:
        results = _uniprot_get(url, None).json().get('results', [])
        if not results:
            print(f"fetch_rank: no UniProt taxonomy entry for taxid {taxid}")
            return None, None
        data = results[0]
        lineage = data.get('lineage', [])
        if data.get('rank') == selected_rank:
            return (data['taxonId'], data['scientificName'])
        for i in range(len(lineage)-1, -1, -1):
            if lineage[i]['rank'] == selected_rank:
                return (lineage[i]['taxonId'], lineage[i]['scientificName'])
        return None, None
    except Exception as e:
        print(f"fetch_rank failed for taxid {taxid}: {e}")
    return None, None


# =============================================================================
# UNIPROT REQUEST HANDLING (timeout + retry)
# =============================================================================

UNIPROT_TIMEOUT = 60  # seconds per request
UNIPROT_MAX_RETRIES = 4
UNIPROT_RETRY_STATUS = {429, 500, 502, 503, 504}


class UniProtError(RuntimeError):
    """UniProt could not be reached or returned an error."""


def _uniprot_get(url, params):
    """
    GET request to UniProt with a timeout, retried on 429 / 5xx / network errors.
    Returns the response, raises UniProtError if every attempt failed.
    """
    last_error = None
    for attempt in range(1, UNIPROT_MAX_RETRIES + 1):
        try:
            response = requests.get(url, params=params, timeout=UNIPROT_TIMEOUT)
            if response.status_code in UNIPROT_RETRY_STATUS:
                last_error = f"HTTP {response.status_code}"
            else:
                response.raise_for_status()
                return response
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_error = e.__class__.__name__
        except requests.exceptions.RequestException as e:
            raise UniProtError(f"UniProt request failed: {e}") from e
        if attempt < UNIPROT_MAX_RETRIES:
            delay = 2 ** attempt
            print(f"UniProt: {last_error}, retry {attempt}/{UNIPROT_MAX_RETRIES - 1} in {delay}s")
            time.sleep(delay)
    raise UniProtError(f"UniProt did not respond correctly after {UNIPROT_MAX_RETRIES} attempts ({last_error})")


def requests_get(url, params):
    """
    Fetch all pages of a UniProt search. Every page (first and following ones, via the
    'Link: next' header) gets a timeout and retries; raises UniProtError on failure
    instead of silently returning partial or empty results.
    """
    results = []
    response = _uniprot_get(url, params)
    results.extend(response.json().get("results", []))
    page = 1
    while response.links.get("next", {}).get("url"):
        page += 1
        response = _uniprot_get(response.links["next"]["url"], None)
        results.extend(response.json().get("results", []))
    if page > 1:
        print(f"UniProt: {len(results)} results retrieved over {page} pages")
    return results

async def create_uniprot_fasta(base_url, params, loading_spinner):
    identifier = datetime.now().strftime("%d%m%Y%H%M%S")
    fasta_file = f"{identifier}_Uniprot.fasta"
    loading_spinner.set_visibility(True)
    try:
        # Server-side FASTA creation can be long: same generous timeout as create_ncbi_fasta
        # (httpx's default would be 5 seconds)
        async with httpx.AsyncClient(timeout=360000) as client:
            response = await client.post(f"{config.API_BASE_URL}/create_uniprot_fasta", json={"base_url": base_url, "params": params, "fasta_file": fasta_file})
            if response.status_code == 200:
                data = response.json()
                print(f"Response from Flask (create_uniprot_fasta): {data}")
                return data['file']
            else:
                print(f"Flask request failed with status code: {response.status_code}")
                return 'Failed'
    except Exception as e:
        print(f"Error occurred (create_uniprot_fasta): {e}")
        return 'Failed'
    finally:
        loading_spinner.set_visibility(False)
        