import streamlit as st
import plotly.graph_objects as go
import plotly.express as px
import numpy as np
import pandas as pd 
from PDU_Func import IO_Data, Activity




def getDurationPieChart(ActSum_df, ColumnName, Title=None, DurationCol='Duration', hole=0.5, height=600, width=600, margin=dict(l=0, r=0, t=50, b=50)):
    ActSum_df[DurationCol] = ActSum_df[DurationCol].astype(float)
    SumDuration_DF = (ActSum_df.groupby([ColumnName])[DurationCol].sum().reset_index())

    # SumDuration_SubAct = (ActSum_df.groupby(['LABEL_SubActivity'])['Duration'].sum().reset_index())


    fig = go.Figure()
    fig.add_trace(go.Pie(labels=SumDuration_DF[ColumnName], hole=hole,
                        values=SumDuration_DF[DurationCol], ))

    LegendDict= {
            'legend':{
                'orientation':'h', 
                'xref':"paper",
                'yref':"container",
                'y':-0.4,
                'x':0.5,
                'xanchor':'center', 
                'yanchor':'bottom', 
                }
            }
    if Title is None:
        Title = ColumnName.split('_')[1]

    fig.update_layout(LegendDict)
    fig.update_layout(
            height=height,
            width=width,
            margin=dict(l=0, r=0, t=20, b=100),
            title={'text': Title, 'x': 0.5, 'xanchor': 'center'},
    )
    return fig

def getDrillingMeterageBarChart(ActSum_df, height=600,width=1200):
    
    ActSum_df['DrillingMeterage'] = ActSum_df['DrillingMeterage'].astype(float)
    # Group by the new 'Date' column and sum the 'DrillingMeterage'
    ActSum_df['Date'] = pd.to_datetime(ActSum_df['Date']).dt.date
    DrilingMeterage_df = ActSum_df.groupby('Date')['DrillingMeterage'].sum().reset_index()
    DrilingMeterage_df

    # Create a bar chart using Plotly
    fig = px.bar(DrilingMeterage_df, x='Date', y='DrillingMeterage',
                labels={'Date': 'Date', 'DrillingMeterage': 'Total Drilling Meterage'},
                )
    fig.update_xaxes(
        dtick="D",)
    fig.update_layout(
        height=height,
        width=width,
        # margin=dict(l=50, r=0, t=50, b=50),
    )
    # Show the plot
    return fig



from matplotlib.colors import to_hex
import matplotlib.pyplot as plt
def getColorList():
    # from matplotlib.colors import to_hex
    tab10_colors = [to_hex(plt.cm.tab10(i)) for i in range(plt.cm.tab10.N)]
    set3_colors = [to_hex(plt.cm.Set3(i)) for i in range(plt.cm.Set3.N)]
    set2_colors = [to_hex(plt.cm.Set2(i)) for i in range(plt.cm.Set2.N)]
    set1_colors = [to_hex(plt.cm.Set1(i)) for i in range(plt.cm.Set1.N)]
    FinalColors = tab10_colors + set3_colors + set2_colors + set1_colors
    return FinalColors
def getTimeVsDepthChart(ActSum_df, height=600,width=1200, ActivityType="LABEL_Activity"):
    """Average bit depth over time, one line per activity.

    Every row is drawn as a step: from the depth of the row before it to its own depth,
    then flat until it ends, with a point every 15 minutes for the hover. The rows of an
    activity are one trace with gaps between them. One trace per row took 14 s for a
    whole well (7,800 rows) and made the browser slow."""
    df = pd.DataFrame({
        'Activity': ActSum_df[ActivityType],
        'BitDepth': pd.to_numeric(ActSum_df['Bit_Depth_avg'], errors='coerce'),
        'StartDateTime': pd.to_datetime(ActSum_df['StartDateTime']),
        'EndDateTime': pd.to_datetime(ActSum_df['EndDateTime']),
    }).dropna(subset=['StartDateTime', 'EndDateTime']).sort_values('StartDateTime', kind='stable')

    start = df['StartDateTime'].to_numpy('datetime64[ns]')
    end = np.maximum(df['EndDateTime'].to_numpy('datetime64[ns]'), start)
    depth = df['BitDepth'].to_numpy(float)
    depth_before = np.concatenate([depth[:1], depth[:-1]])

    # Points of each row: 0 = depth of the row before, then every 15 minutes, the end
    # time, and last an empty point that ends the line.
    step = np.timedelta64(15, 'm')
    n_points = -((start - end) // step) + 3
    row = np.repeat(np.arange(len(df)), n_points)
    point = np.arange(len(row)) - np.repeat(np.cumsum(n_points) - n_points, n_points)
    x = np.minimum(start[row] + np.maximum(point - 1, 0) * step, end[row])
    y = np.where(point == 0, depth_before[row], depth[row])
    y[point == n_points[row] - 1] = np.nan

    # Colors and legend follow the order in which the activities appear
    activity_no, activities = pd.factorize(df['Activity'], use_na_sentinel=False)
    ColorList = getColorList()
    fig = go.Figure()
    for i, activity in enumerate(activities):
        in_activity = activity_no[row] == i
        fig.add_trace(
            go.Scatter(
                x=x[in_activity],
                y=y[in_activity],
                mode='lines',
                name=str(activity),
                line=dict(color=ColorList[i % len(ColorList)], width=4),
                showlegend=True,
            )
        )

    # Update layout for the legend
    legend_layout = {
        'orientation': 'v',
        # 'xref': "paper",
        # 'yref': "container",
        # 'y': -0.3,
        # 'x': 0.5,
        # 'xanchor': 'center',
        # 'yanchor': 'bottom'
    }
    fig.update_layout(legend=legend_layout)

    # Set the plot titles and labels
    fig.update_layout(
        height=height,
        width=width,
        # margin=dict(l=0, r=20, t=0, b=50),
        legend=dict(
                orientation="h",  # Set legend orientation to horizontal
                x=0.5,  # Center the legend horizontally
                xanchor="center",
                font=dict(
                        size=8  # Set font size for the legend
                ),
                y=1.5  # Adjust vertical position of the legend
            ),
        margin=dict(l=50, r=50, t=0, b=20),
        xaxis_title='Datetime',
        yaxis_title='Avg. Bit Depth (m)',
        yaxis_autorange='reversed',  # Reverse the y-axis to show deeper depths at the top
        legend_title='Activity'
    )
    return fig

def getBHA_TripBreakdownChart(BHA_Trip_df, height=400, width=800, RangeDateTime=None):

    BHA_TripBreakdown_fig = go.Figure()
    for BHAActivity in BHA_Trip_df['LABEL_SubActivity'].unique():
        BHA_Trip_df_filter = BHA_Trip_df[BHA_Trip_df['LABEL_SubActivity'] == BHAActivity]
        
        BHA_TripBreakdown_fig.add_trace(go.Bar(
            x=BHA_Trip_df_filter['StartDateTime'],
            y=BHA_Trip_df_filter['Duration'],
            name=BHAActivity,
            # marker_color='blue'
        ))
    #     BHA_Trip_df_filter = BHA_Trip_df[BHA_Trip_df['LABEL_Activity'] == BHAActivity]
        
    #     BHA_TripBreakdown_fig.add_trace(go.Bar(
    #         x=BHA_Trip_df_filter['StartDateTime'],
    #         y=BHA_Trip_df_filter['Duration'],
    #         name=BHAActivity,
    #         # marker_color='blue'
    #     ))
    BHA_TripBreakdown_fig.update_layout(
        height=height,
        width=width,
        # barmode='stack',  # This will group the bars side by side at each x-value (datetime)
        xaxis_title='Datetime',
        yaxis_title='Duration',
        xaxis=dict(type='date'),  # Ensuring x-axis is treated as date
        legend=dict(
                orientation="h",  # Set legend orientation to horizontal
                x=0.5,  # Center the legend horizontally
                xanchor="center",
                y=1.2  # Adjust vertical position of the legend
            ),
        margin=dict(l=50, r=50, t=70, b=50),
    )
    if RangeDateTime is not None:
        BHA_TripBreakdown_fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
    return BHA_TripBreakdown_fig

def getROPchart(ROP_df, height=400, width=800, RangeDateTime=None):

    # display(ROP_df[['MidDateTime', 'LABEL_SubActivity', 'LABEL_Activity', 'DrillingMeteragePerStand', 'OnBottomDurationPerStand', 'StandDuration', 'ROP_OnBottom', 'ROP_Stand']])
    # ROP stand m/hr 

    # Assuming your DataFrame is named df and contains columns 'ROP_OnBottom', 'ROP_Stand', and 'DateTime'
    # First, convert your 'DateTime' column to a datetime type if it's not already
    df = pd.DataFrame(ROP_df)
    # df['DateTime'] = pd.to_datetime(df['DateTime'])

    # Create a new Plotly figure
    ROP_fig = go.Figure()

    # Add ROP_OnBottom as one set of bars
    ROP_fig.add_trace(go.Bar(
        x=df['StartDateTime'],
        y=df['ROP_OnBottom'],
        name='ROP On Bottom',
        marker_color='blue',  # You can choose a color
        #  width=bar_width 
    ))

    # Add ROP_Stand as another set of bars
    ROP_fig.add_trace(go.Bar(
        x=df['StartDateTime'],
        y=df['ROP_Stand'],
        name='ROP Stand',
        marker_color='red',  # You can choose a different color
        #  width=bar_width 
    ))

    # Update the layout
    ROP_fig.update_layout(
        barmode='group',  # This will group the bars side by side at each x-value (datetime)
            bargap=0, # gap between bars of adjacent location coordinates.
        bargroupgap=0, # gap between bars of the same location coordinate.
        # title='ROP On Bottom vs ROP Stand Over Time',
        xaxis_title='Datetime',
        yaxis_title='ROP(m/hr)', # Ensuring x-axis is treated as date
        height=height,
        width=width,
        legend=dict(
                orientation="h",  # Set legend orientation to horizontal
                x=0.5,  # Center the legend horizontally
                xanchor="center",
                y=1.2  # Adjust vertical position of the legend
            ),
        margin=dict(l=50, r=50, t=70, b=50),
    )
    if RangeDateTime is not None:
        ROP_fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
        ROP_fig.update_xaxes(domain=[0.02, 0.98])
    return ROP_fig


def getConnectionTimeChart(ConnectionTime_pivot_df, height=400, width=800, RangeDateTime=None):

    ConnectionTime_fig = go.Figure()
    ConnectionTime_fig.add_trace(go.Bar(
        x=ConnectionTime_pivot_df['StartDatetime'],
        y=ConnectionTime_pivot_df['PreConnectionDuration'],
        name='PreConnection Duration',
        marker_color='blue'
    ))
    ConnectionTime_fig.add_trace(go.Bar(
        x=ConnectionTime_pivot_df['StartDatetime'],
        y=ConnectionTime_pivot_df['ConnectionDuration'],
        name='Connection Duration',
        # marker_color='red'
    ))
    ConnectionTime_fig.add_trace(go.Bar(
        x=ConnectionTime_pivot_df['StartDatetime'],
        y=ConnectionTime_pivot_df['PostConnectionDuration'],
        name='PostConnection Duration',
        # marker_color='blue'
    ))

    ConnectionTime_fig.update_layout(
        height=height,
        width=width,
        barmode='stack',  # This will group the bars side by side at each x-value (datetime)
        xaxis_title='Datetime',
        yaxis_title='Duration',
        legend=dict(
                orientation="h",  # Set legend orientation to horizontal
                x=0.5,  # Center the legend horizontally
                xanchor="center",
                y=1.2  # Adjust vertical position of the legend
            ),
        margin=dict(l=50, r=50, t=70, b=50),
        xaxis=dict(type='date'),  # Ensuring x-axis is treated as date
    ), 
    if RangeDateTime is not None:
        ConnectionTime_fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
        ConnectionTime_fig.update_xaxes(domain=[0.02, 0.98])


    return ConnectionTime_fig


def getStandTimeChart(StandTime_df, height=400, width=800,  RangeDateTime=None):

    fig = go.Figure()

    for DurationCols in [ 'Rotate Drilling', 'Slide Drilling', 'Reaming', 'Connection']:
        # DurationCols = DurationCols.replace(' ', '').replace('Duration', '')
        
        fig.add_trace(go.Bar(
            x=StandTime_df['StartDateTime'],
            y=StandTime_df[DurationCols.replace(' ', '') + "Duration"],
            name=DurationCols,
            # marker_color='blue',  # You can choose a color
            #  width=bar_width 
        ))


    # Update the layout
    fig.update_layout(
        height=height,
        width=width,
        barmode='stack',  # This will group the bars side by side at each x-value (datetime)
        xaxis_title='Datetime',
        yaxis_title='Duration',
        legend=dict(
                orientation="h",  # Set legend orientation to horizontal
                x=0.5,  # Center the legend horizontally
                xanchor="center",
                y=1.2  # Adjust vertical position of the legend
            ),
        margin=dict(l=50, r=50, t=70, b=50),
        xaxis=dict(type='date')  # Ensuring x-axis is treated as date
    )
    if RangeDateTime is not None:
        fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
        fig.update_xaxes(domain=[0.02, 0.98])
    return fig


def getCasingTripChart(CasingTrip_df, height=400, width=800,  RangeDateTime=None):
    
    if CasingTrip_df is not None:
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=CasingTrip_df['StartDateTime'],
            y=CasingTrip_df['Joint Per Hour'],
            name='Casing Trip Duration',
            marker_color='blue',  # You can choose a color
            #  width=bar_width 
        ))
        fig.update_layout(
            height=height,
            width=width,
            barmode='stack',  # This will group the bars side by side at each x-value (datetime)
            xaxis_title='Datetime',
            yaxis_title='Joint/Hour',
            xaxis=dict(type='date'),  # Ensuring x-axis is treated as date
            margin=dict(l=50, r=50, t=70, b=50),
        )
        if RangeDateTime is not None:
            fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
        return fig
    else:
        return None
def getCasingTripBreakdownChart(CasingTripBreakdown_df, height=400, width=800, RangeDateTime=None):
    

    fig = go.Figure()
    for LABEL_SubActivity in CasingTripBreakdown_df['LABEL_SubActivity'].unique():
        CasingTripBreakdown_df_filter = CasingTripBreakdown_df[CasingTripBreakdown_df['LABEL_SubActivity'] == LABEL_SubActivity]
        fig.add_trace(go.Bar(
            x=CasingTripBreakdown_df_filter['StartDateTime'],
            y=CasingTripBreakdown_df_filter['Duration'],
            name=LABEL_SubActivity,
            # marker_color='blue',  # You can choose a color
            #  width=bar_width 
        ))
    fig.update_layout(
        height=height,
        width=width,
        barmode='stack',  # This will group the bars side by side at each x-value (datetime)
        xaxis_title='Datetime',
        yaxis_title='Duration (minutes)',
        bargap=0,
        xaxis=dict(type='date'),  # Ensuring x-axis is treated as date
        legend=dict(
            orientation="h",  # Set legend orientation to horizontal
            x=0.5,  # Center the legend horizontally
            xanchor="center",
            y=1.2  # Adjust vertical position of the legend
        ),
        margin=dict(l=50, r=50, t=70, b=50),
    )
    if RangeDateTime is not None:
        fig.update_xaxes(range=[RangeDateTime[0], RangeDateTime[1]])
    return fig
