import os
import fitz  # PyMuPDF
import polars as pl
import re
import argparse

parser = argparse.ArgumentParser()
parser.add_argument(
    "PDF_FILE",
    nargs="?",
    default="Board_Adopted_Budget_Book_3-21-25.pdf",
    help="Path to the budget PDF file (default: Board_Adopted_Budget_Book_3-21-25.pdf)"
)
args = parser.parse_args()

PDF_FILE = args.PDF_FILE

match = re.search(r"(\d{2})\.pdf$", PDF_FILE)
year_suffix = match.group(1) if match else None
os.makedirs(year_suffix, exist_ok=True)
root=year_suffix

RAW_SECTION_CODES = [
    ('1010', 'Board of Education'), ('1040', 'District Clerk'), ('1060', 'District Meeting'),
    ('1240', 'Chief School Administrator'), ('1310', 'Business Administration'),
    ('1320', 'Auditing'), ('1325', 'Treasurer'), ('1345', 'Purchasing'), ('1380', 'Fiscal Agent Fee'),
    ('1420', 'Legal'), ('1430', 'Personnel'), ('1480', 'Public Information and Services'),
    ('1620', 'Operation of Plant'), 
    ('1621', 'Maintenance of Plant'), ('1622', 'Security'),
    ('1670', 'Central Printing and Mailing'), ('1680', 'Central Data Processing'),
    ('1910-1983', 'Special Items'), ('2010', 'Curriculum Development and Supervision'),
    ('2020', 'Supervision - Regular School'), ('2040', 'Supervision - Special Schools'),
    ('2070', 'Professional Development'), ('2110', 'Teaching - Regular School'),
    ('2250', 'Program for Students with Disabilities School Age'),
    ('2259', 'Program for English Language Learners'), ('2280', 'Occupational Education'),
    ('2330', 'Teaching - Special Schools'), ('2610', 'School Library and Audiovisual'),
    ('2620', 'Educational Television'), ('2630', 'Computer Assisted Instruction'),
    ('2805', 'Attendance'), ('2810', 'Guidance'), ('2815', 'Health Services'),
    ('2820', 'Psychological Services'), ('2825', 'Social Work Services'),
    ('2830', 'Pupil Personnel Services'), ('2850', 'Co-Curricular Activities'),
    ('2855', 'Interscholastic Athletics'), ('5510', 'District Transportation'),
    ('5540', 'Contract Transportation'), ('5550', 'Public Carrier'),
    ('5581', 'Transportation BOCES Services'), ('7310', 'Youth Program'),
    ('9010-9089', 'Employee Benefits'), ('9710', 'Debt Service - Serial Bonds'),
    ('9711', 'Serial Bonds'), ('9731', 'Bond Anticipation Note'),
    ('9789', 'Debt Interest'), ('9901 - 9950', 'Interfund Transfers')
]

def clean_subtotal(val):
    if val in ("-", "", None): return 0.0
    return float(val.replace(",", "").replace("(", "-").replace(")", ""))

# PDF SPAN PARSING
span_records = []
doc = fitz.open(PDF_FILE)

for page_num in range(len(doc)):
    page = doc.load_page(page_num)
    text_dict = page.get_text("dict")
    for block in text_dict["blocks"]:
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                bbox = span.get("bbox", [None]*4)
                span_records.append({
                    "page": page_num,
                    "font": span.get("font", ""),
                    "text": span.get("text", ""),
                    "x0": bbox[0], "y0": bbox[1], "x1": bbox[2], "y1": bbox[3]
                })

initial_df = pl.DataFrame(span_records)
initial_df.write_ipc(os.path.join(root,'df.feather'), compression='lz4')
is_subtotal=pl.col('text').str.contains('Subtotal')
is_bold=pl.col('font')=='Calibri-Bold'
is_line_start = pl.col("text").str.starts_with("A ")
index_on_page=pl.arange(0, pl.len()).over(partition_by="page", order_by='index')

header_text=pl.col('is_bold')&(pl.col('text_count')>=pl.col('page').n_unique())&(pl.col('index_on_page')<9)
is_grand_total=(pl.col('index')>=pl.col('index').filter(pl.col('text')=="Grand Totals:"))

subtotal_id = (
    pl.when(pl.col("is_subtotal"))
    .then(pl.lit(1))
    .otherwise(pl.lit(0))
    .cum_sum()
)

# Line items or non-bold rows should break a subtotal block
break_subtotal_block = (
    is_bold == False
) | is_line_start

# Add a guard against inheriting the subtotal ID after a break
subtotal_id_with_reset = (
    pl.when(is_subtotal)
      .then(pl.col("index"))
      .otherwise(None)
).fill_null(strategy="forward")


# But make it None before the first subtotal
initial_subtotal_id = pl.when(
    break_subtotal_block
).then(None).otherwise(subtotal_id_with_reset)

is_subtotal_block=pl.when((initial_subtotal_id.is_not_null()) & pl.col("is_bold")).then(True).otherwise(False)

is_section_title = (
    is_bold &
    (pl.col("text").str.strip_chars() == pl.col("text").str.strip_chars().str.to_uppercase())
    &
    pl.col("text").str.strip_chars().str.slice(0, 1).str.contains(r"^[A-Z]")
    
)

section_anchor = (
    pl.when(is_section_title)
    .then(pl.col("index"))  # or 'filtered_row_index' if available
    .otherwise(None)
).fill_null(strategy="forward")

section_name = (
    pl.col("text").str.strip_chars().first().over("section_anchor")
)

#section_name = (
#    pl.col("index") ==
#    pl.when(
#        (pl.col("text").str.strip_chars().str.slice(0, 1).str.contains(r"^[A-Z]") &
#        pl.col('text').str.contains('Grand Totals:').not_() &
#        is_subtotal_block)
#    )
#    .then(pl.col("index"))
#    .otherwise(None)
#    .max()
#    .over(initial_subtotal_id)
#    |is_section_title
#)

#subtotal_id = pl.when(is_subtotal_block&section_name.not_()&is_grand_total.not_()).then(initial_subtotal_id).otherwise(None)
subtotal_id = pl.when(is_subtotal_block&is_grand_total.not_()).then(initial_subtotal_id).otherwise(None)
section_index = (
    pl.when(pl.col("section_start"))
    .then(1)
    .otherwise(None)
).cum_sum().fill_null(strategy="forward") - 1

is_block_start = is_line_start | pl.col("is_subtotal")
block_indices = pl.when(is_block_start).then(pl.col("filtered_row_index")).otherwise(None).fill_null(strategy="forward")
line_block_id = pl.when(is_subtotal_block=True).then(None).when(is_bold).then(None).otherwise(block_indices)                                                                                                    
is_sbm_code = pl.col("text").str.strip_chars().str.starts_with("A ")

def extract_clean_numbers(text_expr: pl.Expr) -> pl.Expr:
    return (
        text_expr
        .str.replace_all(",", "")
        .str.extract_all(r"\(?-?\d+\)?|-")
        .list.eval(
            pl.element()
            .str.strip_chars()
            .str.replace_all(r"^\(", "-")  # turn (1234) → -1234
            .str.replace_all(r"\)", "")    # remove closing )
            .str.replace_all(r"^-$", "0")  # convert isolated "-" to "0"
            .cast(pl.Int64)
        )
    )
        
df = (initial_df
        .with_row_index()
        .with_columns(text_count = pl.len().over("text"))
        .with_columns(is_subtotal=is_subtotal)
        .with_columns(is_bold=is_bold)
        .with_columns(initial_subtotal_id=initial_subtotal_id)
        .with_columns(subtotal_id=subtotal_id)
        .with_columns(is_subtotal_block=is_subtotal_block)
        .with_columns(index_on_page=index_on_page)
        .filter(header_text.not_())
        .with_row_index(name='filtered_row_index')
        .with_columns(section_anchor=section_anchor)
        .with_columns(section_name=section_name)
        .with_columns(section_start=pl.when(pl.col('filtered_row_index')==0).then(True).otherwise(pl.col("index") == pl.col("index").min().over("section_name")))
        .with_columns(section_index=section_index)
        .with_columns(is_grand_total=is_grand_total)
        .with_columns(is_line_start=is_line_start)
        .with_columns(is_section_title=is_section_title)
        .with_columns(line_id=line_block_id.rank(method="dense", descending=False)-1)
).with_columns(
    subtotal_text = (
        pl.when(pl.col("subtotal_id").is_not_null())
          .then(pl.col("text").str.join(" ").over("subtotal_id"))
          .otherwise(None)
    ),
    line_block_text = (
        pl.when(pl.col("line_id").is_not_null())
          .then(pl.col("text").str.join(" ").over("line_id"))
          .otherwise(None)
    )
).with_columns(
    section_name=pl.when(pl.col("section_index").is_not_null()).then(pl.col("text").str.strip_chars().first().over("section_index")).otherwise(None)
)

regex = r"(A \d{4}\.\d{3}-\d{2}-\d{4})\s+(.*?)\s+(-?\d+|-)\s+(-?\d+|-)\s+(-?\d+|-)"

minus_3_index = pl.col('values').list.get(-3,null_on_oob=True).cast(pl.Int64)
minus_2_index = pl.col('values').list.get(-2,null_on_oob=True).cast(pl.Int64)
maybe_change = minus_3_index-minus_2_index

line_items = (
    df.filter(pl.col("line_id").is_not_null())
    .group_by("line_id")
    .agg(
      section_name=pl.col('section_name').first(),
      raw_text=pl.col('text').str.join(' ')
    ).with_columns(
      normalized_raw = (
                        pl.col("raw_text")
                        .str.replace_all(",", "")
                        .str.replace_all(r"\(", "-")
                        .str.replace_all(r"\)", "")
                        .str.replace_all(r"\s+", " ")
                        .str.strip_chars()
                    ),
    ).with_columns(
        sbm_code = pl.col("normalized_raw").str.extract(regex, 1),
        description = pl.col("normalized_raw").str.extract(regex, 2),
        precleaned_text = pl.col("raw_text").str.replace(r"^A \d{4}\.\d{3}-\d{2}-\d{4}", ""),
    ).with_columns(
      values = extract_clean_numbers(pl.col("precleaned_text")),
    )
    .with_columns(
        n = pl.col("values").list.len(),
        Change = pl.col("values").list.get(-1).cast(pl.Int64),
    ).with_columns(
        Proposed=(pl.when(pl.col("n") == 1)
                    .then(pl.lit(0))
                    .when((pl.col("n")==2)&(pl.col('Change')<=0))
                    .then(pl.lit(0))
                    .when((pl.col("n")==2)&(pl.col('Change')>0))
                    .then(pl.col('values').list.get(-2,null_on_oob=True).cast(pl.Int64))
                    .when(pl.col("n")>=3)
                    .then(pl.when(maybe_change==pl.col('Change'))
                            .then(minus_3_index)
                            .when(pl.col('Change')==minus_2_index)
                            .then(minus_2_index)
                            .when(pl.col('Change')==0) # We dont really know whats going on.
                            .then(minus_3_index)
                            .when(pl.col('Change')!=0)
                            .then(minus_3_index)
                            .otherwise(pl.lit(0)) #Incl' .when(-pl.col('Change')==minus_2_index)
                        )
                 ),
        Adopted=(pl.when(pl.col("n") == 1)
                    .then(pl.lit(0))
                    .when((pl.col("n")==2)&(pl.col('Change')<=0))
                    .then(pl.col('values').list.get(-2,null_on_oob=True).cast(pl.Int64))
                    .when((pl.col("n")==2)&(pl.col('Change')>0))
                    .then(pl.lit(0))
                    .when(pl.col("n")>=3)
                    .then(pl.when(maybe_change==pl.col('Change'))
                            .then(minus_2_index)
                            .when(pl.col('Change')==minus_2_index)
                            .then(pl.lit(0))
                            .when(-pl.col('Change')==minus_2_index)
                            .then(minus_2_index) 
                            .when(pl.col('Change')==0) # We dont really know whats going on.
                            .then(minus_2_index)
                            .when(pl.col('Change')!=0)
                            .then(minus_2_index)
                            .otherwise(pl.lit(0))
                        )      
                 )
    )
    .with_columns(
        is_valid = (pl.col("Proposed") - pl.col("Adopted")) == pl.col("Change")
    )
)

subtotals = pl.concat([
    # Regular subtotal rows
    df.filter(pl.col("subtotal_id").is_not_null() & (pl.col("section_start") == False))
      .group_by("subtotal_id")
      .agg(
          section_name = pl.col("section_name").first(),
          raw_text = pl.col("text").str.join(" "),
          
      )
      .with_columns(
          values = extract_clean_numbers(pl.col("raw_text")),

      ).with_columns(
          Proposed = pl.col("values").list.get(0),
          Adopted  = pl.col("values").list.get(1),
          Change   = pl.col("values").list.get(2)
      )
      .select("section_name", "Proposed", "Adopted", "Change", 'values','raw_text'),

    # Missing subtotal rows
    df.filter(
        pl.col("is_bold") &
        pl.col("section_index").is_in(
            df.filter(pl.col("is_bold"))
              .group_by("section_index")
              .agg(pl.col("is_subtotal").sum())
              .filter(pl.col("is_subtotal") != 1)
              .select("section_index")
              .to_series()
        ) &
        pl.col("is_grand_total").not_() &
        pl.col("section_start").not_()
    )
    .group_by("section_index")
    .agg(
        section_name = pl.col("section_name").first(),
        raw_text = pl.col("text").str.join(" ")
    )
    .with_columns(
        values = extract_clean_numbers(pl.col("raw_text")),
    ).with_columns(
        Proposed = pl.col("values").list.get(0),
        Adopted  = pl.col("values").list.get(1),
        Change   = pl.col("values").list.get(2)
    )
    .select("section_name", "Proposed", "Adopted", "Change",  'values','raw_text')
]).with_columns(is_valid = (pl.col("Proposed") - pl.col("Adopted")) == pl.col("Change"))
line_items.write_ipc(os.path.join(root,'line_items.feather'))
subtotals.write_ipc(os.path.join(root,'subtotals.feather'))

li_misrec=line_items.with_columns(Calculated_Change=pl.col('Proposed')-pl.col('Adopted')).filter(pl.col('Change')!=pl.col('Calculated_Change'))
li_misrec.write_ipc(os.path.join(root,'li_misrec.feather'))
print(li_misrec)

line_item_subtotals=line_items.group_by('section_name').agg(pl.col('Proposed').sum(), pl.col('Adopted').sum(), pl.col('Change').sum())
diff_cols={f'{x[0]}_diff':pl.col(x)-pl.col(f'{x}_sub') for x in ['Proposed','Adopted','Change']}
subtotal_misrec=(line_item_subtotals.join(subtotals, on='section_name', how='full', coalesce=True, suffix='_sub')
                    .with_columns(**diff_cols)
                    .filter((pl.col('P_diff').abs()>0)|(pl.col('A_diff').abs()>0)|(pl.col('C_diff').abs()>0))
).select(['section_name',
 'Proposed',
 'Adopted',
 'Change',
 'Proposed_sub',
 'Adopted_sub',
 'Change_sub',
 'P_diff',
 'A_diff',
 'C_diff'])

subtotal_misrec.write_ipc(os.path.join(root,'subtotal_misrec.feather'))
print(subtotal_misrec)

missing_regex=r'(\d+)\s+(\d+)\s+(\d+)'
grand_totals=(df.filter(is_grand_total)['text'].head(n=2).tail(n=1).to_frame().with_columns(clean_text=extract_clean_numbers(pl.col('text')))
.with_columns(Proposed=pl.col('clean_text').list.get(0).cast(pl.Int64),
              Adopted=pl.col('clean_text').list.get(1).cast(pl.Int64),
              Change=pl.col('clean_text').list.get(2).cast(pl.Int64),                                                                                                                              
).select('Proposed','Adopted','Change')
)

subtotal_line=subtotals.select(pl.col('Proposed').sum(), pl.col('Adopted').sum(), pl.col('Change').sum()).with_columns(name=pl.lit('Subtotal')).select('name','Proposed','Adopted','Change')
li_line=line_items.select(pl.col('Proposed').sum(), pl.col('Adopted').sum(), pl.col('Change').sum()).with_columns(name=pl.lit('Line Items')).select('name','Proposed','Adopted','Change')
gt_misrec=pl.concat((subtotal_line, li_line)).join(grand_totals, how='cross', suffix='_grand').with_columns(
    **{f'{x}_diff':pl.col(x)-pl.col(f'{x}_grand') for x in ['Proposed','Adopted','Change']}
)
gt_misrec.write_ipc(os.path.join(root,'gt_misrec.feather'))
print(gt_misrec)
