import asyncio
import traceback
from nicegui import ui
import config
from uniprot import fetch_taxonomy, fetch_uniprot_data, fetch_rank
from ncbi import fetch_ncbi_proteins, fetch_ncbi_genes

current_search_task = None


def set_status(text):
    """Progress message shown under the spinner (safe to call from worker threads)."""
    config.search_status = text
    if text:
        print(text)


def ncbi_progress(kind):
    """Progress callback for NCBI downloads, called from the worker thread."""
    def callback(done, total):
        set_status(f'NCBI: {done}/{total} {kind} downloaded...')
    return callback


def show_search_error(e):
    """Replace the spinner by a readable error message (full traceback in console + collapsible)."""
    tb = traceback.format_exc()
    print("Full traceback:")
    print(tb)
    config.table_container.clear()
    with config.table_container:
        ui.label('Search failed').classes('text-2xl font-bold text-red-600')
        ui.markdown(f'**{type(e).__name__}:** {e}')
        ui.markdown('External databases (UniProt / NCBI) may be temporarily unavailable '
                    'or overloaded. Please try again in a few minutes.').classes('text-gray-600')
        with ui.expansion('Technical details').classes('w-full'):
            ui.code(tb).classes('w-full')
    finish_search(success=True)  # Show table container with the error
    ui.notify(f'Search failed: {e}', color='negative', timeout=10000)

async def search_genes(gene_name, taxonomy_name, selected_rank):
    global current_search_task
    
    if not gene_name:
        ui.notify('Please enter a gene name.')
        return {'success': False, 'error': 'No gene name provided'}
    
    config.current_search_type = 'gene'
    
    start_search()
    
    try:
        current_search_task = asyncio.current_task()
        config.search_params['uniprot'] = False
        config.search_params['ncbi'] = True
        config.search_params['term'] = gene_name
        gene_rank_dict = {}
        
        loop = asyncio.get_event_loop()
        
        ui.notify('Searching in NCBI...', color='info')
        if taxonomy_name:
            set_status(f'Looking up taxonomy "{taxonomy_name}" in UniProt...')
        taxo = await loop.run_in_executor(None, fetch_taxonomy, taxonomy_name) if taxonomy_name else None
        taxid = taxo['taxid'] if taxo else None
        config.search_params['taxid'] = taxid     
        
        # Fetch genes from NCBI
        set_status('Searching mRNA sequences in NCBI (this can take a few minutes)...')
        ncbi_genes = await loop.run_in_executor(None, fetch_ncbi_genes, gene_name, taxid, None, ncbi_progress('mRNA'))
        set_status('Resolving taxonomic ranks...')
        ncbi_genes_correct_rank = await update_taxonomic_rank(
            ncbi_genes, gene_rank_dict, selected_rank, 'taxid', 'scientific_name'
        )
        
        print("NCBI search completed.")
        config.ncbi_genes = ncbi_genes_correct_rank
        config.selected_data = config.ncbi_genes

        # Count species
        ncbi_species_count = count_species(config.ncbi_genes, 'taxid')

        # Display results
        with config.table_container:
            ui.label('Search Results').classes(f'text-2xl font-bold text-[{config.VIOLET_COLOR}]')
            search_results_text = f'Search results for "{gene_name}"'
            if taxonomy_name:
                search_results_text += f' in taxonomy "{taxonomy_name}"'
            ui.markdown(search_results_text)
            ui.markdown(
                f'Found **{len(config.ncbi_genes)}** entries '
                f'in **{ncbi_species_count}** species '
            )

        # Finish search successfully
        finish_search(success=True)
        
        return {
            'success': True,
            'gene_name': gene_name,
            'taxonomy_name': taxonomy_name,
            'ncbi_genes': ncbi_genes_correct_rank,
            'ncbi_species_count': ncbi_species_count,
            'total_species': ncbi_species_count
        }
                                 
    except asyncio.CancelledError:
        # Search was cancelled, reset state
        reset_search_state()
        print("Gene search was cancelled")
        return {'success': False, 'error': 'Search was cancelled'}
        
    except Exception as e:
        show_search_error(e)
        return {'success': False, 'error': str(e)}

async def search_protein(protein_name, taxonomy_name, selected_rank):
    global current_search_task
    
    if not protein_name:
        ui.notify('Please enter a protein name.')
        return {'success': False, 'error': 'No protein name provided'}
    
    # Set search type for unified selection system
    config.current_search_type = 'protein'
    
    # Start new search
    start_search()
    
    try:
        current_search_task = asyncio.current_task()
        
        config.search_params['uniprot'] = True
        config.search_params['ncbi'] = True
        config.search_params['term'] = protein_name
        protein_rank_dict = {}
        
        loop = asyncio.get_event_loop()
        
        # Get taxonomy if specified
        if taxonomy_name:
            set_status(f'Looking up taxonomy "{taxonomy_name}" in UniProt...')
        taxo = await loop.run_in_executor(None, fetch_taxonomy, taxonomy_name) if taxonomy_name else None
        taxid = taxo['taxid'] if taxo else None
        config.search_params['taxid'] = taxid
        
        # Search in UniProt
        ui.notify('Searching in UniProtKB...', color='info')
        set_status('Searching proteins in UniProtKB...')
        uniprot_proteins = await loop.run_in_executor(None, fetch_uniprot_data, protein_name, taxid)
                
        # Update taxonomic ranks for UniProt proteins
        set_status('Resolving taxonomic ranks (UniProtKB)...')
        uniprot_proteins_correct_rank = await update_taxonomic_rank(
            uniprot_proteins, protein_rank_dict, selected_rank, 'organism.taxonId', 'organism.scientificName'
        )
        
        # Add mRNA information for UniProt proteins
        for prot in uniprot_proteins_correct_rank:
            original_crossrefs = prot.get('uniProtKBCrossReferences', [])
            nucleotide_ref = extract_nucleotide_reference(original_crossrefs)
            prot['mRNA'] = nucleotide_ref
            
        print("UniProt search completed.")
        
        # Search in NCBI
        ui.notify('Searching in NCBI...', color='info')
        set_status('Searching proteins in NCBI (this can take a few minutes)...')
        ncbi_proteins = await loop.run_in_executor(None, fetch_ncbi_proteins, protein_name, taxid, None, ncbi_progress('proteins'))
        set_status('Resolving taxonomic ranks (NCBI)...')
        
        # Update taxonomic ranks for NCBI proteins
        ncbi_proteins_correct_rank = await update_taxonomic_rank(
            ncbi_proteins, protein_rank_dict, selected_rank, 'taxid', 'scientific_name'
        )
        
        print("NCBI search completed.")
        
        # Store results in config
        config.uniprot_proteins = uniprot_proteins_correct_rank
        config.ncbi_proteins = ncbi_proteins_correct_rank
        config.all_proteins = uniprot_proteins_correct_rank + ncbi_proteins_correct_rank
        config.selected_data = config.all_proteins

        # Count species
        uniprot_species_count = count_species(config.uniprot_proteins, 'organism.taxonId')
        ncbi_species_count = count_species(config.ncbi_proteins, 'taxid')
        
        # Count total unique species
        all_taxids = set()
        for protein in config.all_proteins:
            taxid = protein.get('organism', {}).get('taxonId') or protein.get('taxid', 'Unknown')
            all_taxids.add(taxid)
        total_species = len(all_taxids)

        # Display results
        with config.table_container:
            ui.label('Search Results').classes(f'text-2xl font-bold text-[{config.VIOLET_COLOR}]')
            search_results_text = f'Search results for "{protein_name}"'
            if taxonomy_name:
                search_results_text += f' in taxonomy "{taxonomy_name}"'
            ui.markdown(search_results_text)
            ui.markdown(
                f'Found **{len(config.uniprot_proteins)}** UniProtKB entries '
                f'in **{uniprot_species_count}** species and '
                f'**{len(config.ncbi_proteins)}** NCBI entries '
                f'in **{ncbi_species_count}** species '
                f'(Total: **{len(config.all_proteins)}** '
                f'in **{total_species}** unique species)'
            )

        # Finish search successfully
        finish_search(success=True)
        
        return {
            'success': True,
            'protein_name': protein_name,
            'taxonomy_name': taxonomy_name,
            'uniprot_proteins': uniprot_proteins_correct_rank,
            'ncbi_proteins': ncbi_proteins_correct_rank,
            'uniprot_species_count': uniprot_species_count,
            'ncbi_species_count': ncbi_species_count,
            'total_species': total_species
        }
    
    except asyncio.CancelledError:
        # Search was cancelled, reset state
        reset_search_state()
        print("Protein search was cancelled")
        return {'success': False, 'error': 'Search was cancelled'}
                    
    except Exception as e:
        show_search_error(e)
        return {'success': False, 'error': str(e)}
        
def reset_search_state():
    config.table_container.clear()
    config.table_container.set_visibility(False)
    
    config.sequence_selection_container.clear()
    config.sequence_selection_container.set_visibility(False)
    
    config.length_distribution_container.clear()
    config.length_distribution_container.set_visibility(False)
    
    config.uniprot_proteins = []
    config.ncbi_proteins = []
    config.ncbi_genes = []
    config.all_proteins = []
    
    config.loading_spinner.set_visibility(False)
    set_status('')

def start_search():
    global current_search_task
    
    # Cancel any ongoing search
    if current_search_task and not current_search_task.done():
        current_search_task.cancel()
    
    reset_search_state()
    
    config.loading_spinner.set_visibility(True)

def finish_search(success=True):
    config.loading_spinner.set_visibility(False)
    set_status('')
    if success:
        config.table_container.set_visibility(True)

def extract_nucleotide_reference(cross_references):
    if not cross_references:
        return None
    
    refseq_ref = None
    mrna_ref = None
    
    for ref in cross_references:
        database = ref.get('database', '')
        ref_id = ref.get('id', '')
        
        if database == 'RefSeq':
            properties = ref.get('properties', [])
            for prop in properties:
                if prop.get('key') == 'NucleotideSequenceId':
                    refseq_ref = prop.get('value')
            
        elif database == 'EMBL':
            properties = ref.get('properties', [])
            for prop in properties:
                if prop.get('key') == 'MoleculeType' and prop.get('value') == 'mRNA':
                    mrna_ref = ref_id
                    break
    
    return refseq_ref or mrna_ref

async def update_taxonomic_rank(items, rank_dict, selected_rank, taxid_key, name_key):
    loop = asyncio.get_event_loop()
    processed_items = []
    
    for item in items:
        if '.' in taxid_key:
            keys = taxid_key.split('.')
            taxid = item
            for key in keys:
                taxid = taxid.get(key) if isinstance(taxid, dict) else None
        else:
            taxid = item.get(taxid_key)
            
        if '.' in name_key:
            keys = name_key.split('.')
            scientific_name = item
            for key in keys:
                scientific_name = scientific_name.get(key) if isinstance(scientific_name, dict) else None
        else:
            scientific_name = item.get(name_key)
        
        # Only process rank if the scientific name has more than 2 words (not species level)
        if scientific_name and scientific_name.count(' ') > 1:
            if taxid in rank_dict:
                updated_taxid, updated_scientific_name = rank_dict[taxid]
            else:
                updated_taxid, updated_scientific_name = await loop.run_in_executor(None, fetch_rank, taxid, selected_rank)
                rank_dict[taxid] = (updated_taxid, updated_scientific_name)
            
            if not updated_taxid:
                continue
                
            if '.' in taxid_key:
                keys = taxid_key.split('.')
                target = item
                for key in keys[:-1]:
                    target = target[key]
                target[keys[-1]] = updated_taxid
            else:
                item[taxid_key] = updated_taxid
                
            if '.' in name_key:
                keys = name_key.split('.')
                target = item
                for key in keys[:-1]:
                    target = target[key]
                target[keys[-1]] = updated_scientific_name
            else:
                item[name_key] = updated_scientific_name
        
        processed_items.append(item)
    
    return processed_items

def count_species(items, taxid_key):
    taxids = set()
    for item in items:
        if '.' in taxid_key:
            keys = taxid_key.split('.')
            taxid = item
            for key in keys:
                taxid = taxid.get(key) if isinstance(taxid, dict) else None
        else:
            taxid = item.get(taxid_key)
        taxids.add(taxid if taxid else 'Unknown')
    return len(taxids)

