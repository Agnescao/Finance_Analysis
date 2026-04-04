 
query:compare the revenue and net profit growth rate of standard chartered vs citi

示例问题：比较渣打和花旗在 2025 年的收入和净利润增长率
示例回答：
# Standard Chartered vs Citi: Revenue and Net Profit Growth Rate
                                                                                                                                                                                                                                    
  ## Scope                                                                                                                                                                                                                          
  This comparison is based only on the local PDF reports under `data/reports` and their parsed text under `data/mineru`.                                                                                                            
                                                                                                                                                                                                                                    
  Because your query does not specify a year, I use the latest full-year annual reports available in this project:                                                                                                                  
  - Standard Chartered: 2025 Annual Report                                                                                                                                                                                          
  - Citi: 2025 Annual Report                                                                                                                                                                                                        
                                                                                                                                                                                                                                    
  I also include 2024 figures as a reference baseline where useful.                                                                                                                                                                 
                                                                                                                                                                                                                                    
  ## Calculation Basis                                                                                                                                                                                                              
                                                                                                                                                                                                                                    
  ### Standard Chartered                                                                                                                                                                                                            
  - 2025 revenue growth:                                                                                                                                                                                                            
    - The local 2025 annual report states: operating income grew by **6%** to **$20.9 billion**.                                                                                                                                    
    - Source location in parsed PDF content: `standard-chartered-2025-annual-report_content_list.json`, `page_idx = 18` (roughly PDF page 19).
  - 2025 net profit growth:                                                                                                                                                                                                         
    - I did **not** find a directly disclosed “net profit growth rate” sentence in the local extracted annual-report summary text.                                                                                                  
    - The closest disclosed profit growth metric is:                                                                                                                                                                                
      - **Underlying profit before tax up 18%** to **$7.9 billion**                                                                                                                                                                 
      - same source block as above, `page_idx = 18`                                                                                                                                                                                 
    - So for Standard Chartered, exact net profit growth is **not directly disclosed in the retrieved local summary text**; **18% PBT growth** is only a proxy, not the same metric as net profit.                                  
  - 2024 reference:
    - Operating income growth: **14%** to **$19.7 billion**                                                                                                                                                                         
    - Underlying profit before tax growth: **21%** to **$6.8 billion**                                                                                                                                                              
    - Source: `standard-chartered-2024-annual-report_content_list.json`, `page_idx = 25` (roughly PDF page 26)                                                                                                                      
                                                                                                                                                                                                                                    
  ### Citi                                                                                                                                                                                                                          
  - 2025 revenue growth:                                                                                                                                                                                                            
    - The local 2025 annual report states:                                                                                                                                                                                          
      - **Revenue $85.2B**                                                                                                                                                                                                          
      - `REVENUE SNAPSHOT (YoY)`                                                                                                                                                                                                    
    - Source: `citi-2025-annual-report_content_list.json`, `page_idx = 6` (roughly PDF page 7)                                                                                                                                      
    - In the local report narrative, Citi also states:                                                                                                                                                                              
      - **revenues increased 6% in 2025**                                                                                                                                                                                           
  - 2025 net profit growth:                                                                                                                                                                                                         
    - The local 2025 annual report states:                                                                                                                                                                                          
      - **Net income increased 13% versus the prior year**                                                                                                                                                                          
    - Source: `citi-2025-annual-report_content_list.json`, `page_idx = 19` (roughly PDF page 20)                                                                                                                                    
  - 2024 reference:                                                                                                                                                                                                                 
    - Net income was **$12.7B**, up **37%** from the prior year                                                                                                                                                                     
    - Source text exists in local parsed 2024 annual report                                                                                                                                                                         
    - `Net income increased 37% versus the prior year` appears in `citi-2024-annual-report_content_list.json`, around `page_idx = 15`                                                                                               
                                                                                                                                                                                                                                    
  ## Comparison                                                                                                                                                                                                                     
                                                                                                                                                                                                                                    
  | Metric | Standard Chartered | Citi |                                                                                                                                                                                            
  |---|---|---|                                                                                                                                                                                                                     
  | Latest full-year basis used | 2025 vs 2024 | 2025 vs 2024 |                                                                                                                                                                     
  | Revenue growth rate | **+6%** operating income growth | **+6%** revenue growth |                                                                                                                                                
  | Net profit growth rate | **Not directly disclosed** in the retrieved local annual-report summary text | **+13%** net income growth |                                                                                            
  | Closest profit proxy if net profit unavailable | **Underlying profit before tax +18%** | Not needed |                                                                                                                           
                                                                                                                                                                                                                                    
  ## Conclusion                                                                                                                                                                                                                     
  - On the **revenue** side, the local PDF content in this project shows **Standard Chartered and Citi were both at +6%** in the latest full-year comparison.                                                                       
  - On the **net profit** side, the local PDF content clearly gives **Citi at +13% net income growth**.                                                                                                                             
  - For **Standard Chartered**, the local retrieved PDF text does **not** directly disclose a net profit growth rate in the same way; the closest disclosed profit-growth figure is **underlying profit before tax +18%**, which    
  should be treated as a **proxy**, not as exact net profit growth.

  ## Important Note
  If you want, I can next turn this into a stricter output format like:
  1. pure markdown report
  2. markdown with explicit source file paths
  3. markdown that separates `exact disclosed metric` and `proxy metric`
